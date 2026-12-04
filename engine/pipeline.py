"""Pipeline: baja datos, corre todos los agentes de cálculo y escribe JSON para el dashboard.

Uso:
    python -m engine.pipeline            # corrida diaria
    python -m engine.pipeline --weekly   # además, backtest walk-forward completo

Las tenencias NO están en el repositorio. Se leen de la variable de entorno
PORTFOLIO_JSON (un secreto de GitHub), p. ej. {"SPY": 0.855, "BTC": 0.145}.
En los JSON públicos solo aparecen porcentajes, nunca montos.
"""
from __future__ import annotations

import argparse
import json
import os
import traceback
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from . import signals
from .backtest import walkforward as wf
from .data import fetch, quality, universe
from .models.regime import (RegimeModel, conditional_stats, crypto_features,
                            empirical_markov, market_features)
from .portfolio import optimize as opt
from .portfolio.allocate import bl_regime_target, regime_mixture
from .risk import metrics, montecarlo

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "data"

CORE_ETF = ["SPY", "QQQ", "IWM", "DIA", "EFA", "EEM", "EWZ", "GLD", "SLV", "IEF", "TLT",
            "HYG", "BIL", "XLK", "XLF", "XLE", "XLV", "XLI", "XLP", "XLY", "XLU", "XLB",
            "XLRE", "XLC", "SMH", "ARKK", "FXI", "IBIT"]
ALLOC_ASSETS = ["SPY", "QQQ", "EEM", "GLD", "BTC", "BIL"]   # solo lo operable en Bull Market/Binance
# (IEF/TLT no cotizan como CEDEAR; BIL representa la liquidez en dólares: caución o MEP)


def _clean(o):
    """JSON seguro: sin NaN/inf, sin arrays de numpy, sin claves privadas (_mu, _cov)."""
    if isinstance(o, dict):
        return {str(k): _clean(v) for k, v in o.items() if not str(k).startswith("_")}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    if isinstance(o, (np.floating, float)):
        return None if not np.isfinite(o) else round(float(o), 6)
    if isinstance(o, np.integer):
        return int(o)
    if isinstance(o, np.ndarray):
        return _clean(o.tolist())
    if isinstance(o, pd.DataFrame):
        return _clean(o.to_dict(orient="records"))
    if isinstance(o, pd.Timestamp):
        return str(o.date())
    return o


def _write(name: str, obj):
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{name}.json").write_text(json.dumps(_clean(obj), ensure_ascii=False, indent=1))


def load_settings():
    return yaml.safe_load((ROOT / "config" / "settings.yaml").read_text())


def portfolio_weights() -> tuple[dict, bool]:
    raw = os.environ.get("PORTFOLIO_JSON")
    if raw:
        w = json.loads(raw)
        tot = sum(w.values())
        return {k: v / tot for k, v in w.items()}, True
    return {"SPY": 0.855, "BTC": 0.145}, False


def run(weekly: bool = False):
    S = load_settings()
    status: dict[str, str] = {}

    def step(name, fn):
        try:
            fn()
            status[name] = "ok"
        except Exception as e:
            status[name] = f"error: {e}"
            traceback.print_exc()

    ctx: dict = {}

    # ---------------------------------------------------------- datos base
    def load_data():
        px = fetch.yf_close(CORE_ETF, start="2004-01-01")
        try:
            btc = fetch.binance_klines("BTCUSDT")
        except Exception:
            btc = fetch.yf_close(["BTC-USD"], start="2014-09-01")["BTC-USD"]
        try:  # historia previa a Binance (2014-2017) desde Yahoo
            old = fetch.yf_close(["BTC-USD"], start="2014-09-01")["BTC-USD"]
            btc = pd.concat([old[old.index < btc.index[0]], btc])
        except Exception:
            pass
        px["BTC"] = btc.reindex(px.index.union(btc.index)).ffill().reindex(px.index)
        ctx["calidad_antes"] = quality.check_prices(px)
        px = quality.clean_jumps(px)
        ctx["calidad_despues"] = quality.check_prices(px)
        ctx["px"], ctx["btc"] = px, btc
        ctx["macro"] = fetch.fred()
        wk = px.resample("W-FRI").last()
        ctx["wret"] = wk.pct_change(fill_method=None)
    step("datos", load_data)
    if "px" not in ctx:
        _write("meta", {"estado": status, "generado": pd.Timestamp.now('UTC').isoformat()})
        return

    px, macro, wret = ctx["px"], ctx["macro"], ctx["wret"]

    # ---------------------------------------------------------- régimen de mercado
    def market_regime():
        F = market_features(px, macro)
        m = RegimeModel(tuple(S["regimenes"]["estados_candidatos"]),
                        n_inits=S["regimenes"]["inicializaciones"]).fit(
            F, asset_ret=wret["SPY"].reindex(F.index))
        pr = m.filter(F)
        cs = conditional_stats(wret[[a for a in ALLOC_ASSETS if a in wret]].fillna(0), pr)
        ctx["mkt_model"], ctx["mkt_probs"], ctx["mkt_cs"] = m, pr, cs
        _write("regimen_mercado", {
            "resumen": m.summary(pr),
            "historia": {"fechas": [str(d.date()) for d in pr.index[-520:]],
                         "probs": pr.iloc[-520:].round(4).values.tolist()},
            "spy_historia": wk_series(px["SPY"], 520),
            "estadisticas_por_regimen": cs,
            "variables_hoy": F.iloc[-1].round(4).to_dict(),
            "markov_empirico_spy": empirical_markov(wret["SPY"]),
            "metodo": "HMM gaussiano, covarianza completa, n de estados por BIC, "
                      "probabilidades filtradas (sin mirar el futuro).",
        })
    step("regimen_mercado", market_regime)

    # ---------------------------------------------------------- régimen BTC
    def btc_regime():
        F = crypto_features(ctx["btc"])
        bret = ctx["btc"].resample("W-FRI").last().pct_change()
        m = RegimeModel((2, 3, 4), n_inits=S["regimenes"]["inicializaciones"]).fit(
            F, asset_ret=bret.reindex(F.index))
        pr = m.filter(F)
        both = wret[["SPY", "BTC"]].dropna()
        corr = {}
        if "mkt_probs" in ctx:
            P = ctx["mkt_probs"].shift(1).reindex(both.index).dropna()
            lab = P.values.argmax(1)
            for k, nm in enumerate(P.columns):
                sub = both.reindex(P.index)[lab == k]
                if len(sub) > 20:
                    corr[nm] = round(float(sub.corr().iloc[0, 1]), 3)
        _write("regimen_btc", {
            "resumen": m.summary(pr),
            "historia": {"fechas": [str(d.date()) for d in pr.index[-400:]],
                         "probs": pr.iloc[-400:].round(4).values.tolist()},
            "btc_historia": wk_series(ctx["btc"], 400),
            "markov_empirico_btc": empirical_markov(bret),
            "correlacion_spy_btc_por_regimen_mercado": corr,
            "correlacion_spy_btc_52s": round(float(both.iloc[-52:].corr().iloc[0, 1]), 3),
        })
    step("regimen_btc", btc_regime)

    # ---------------------------------------------------------- técnico
    def technical():
        tech = signals.technical_table(px.drop(columns=["BIL"], errors="ignore"))
        _write("tecnico_core", tech)
    step("tecnico", technical)

    # ---------------------------------------------------------- universo operable
    def operable():
        ced = universe.cedears(S)
        out = {"cedears_total": int(len(ced))}
        if not ced.empty:
            liq = ced[ced["liquido"]].copy()
            us = liq["us_ticker"].tolist()
            upx = fetch.yf_close(us, start=str((pd.Timestamp.today() - pd.Timedelta(days=420)).date()))
            last = upx.ffill().iloc[-1]
            ced2 = universe.infer_ratio_and_ccl(liq, last)
            tech = signals.technical_table(upx)
            ced2 = ced2.merge(tech, left_on="us_ticker", right_on="activo", how="left")
            out["cedears_liquidos"] = int(len(ced2))
            out["ccl_implicito_mediana"] = float(ced2["ccl_implicito"].median())
            out["cedears"] = ced2[[c for c in [
                "byma", "us_ticker", "c_ARS", "c_USD_MEP", "c_USD_CABLE", "volumen_ars",
                "spread_rel", "ratio", "ccl_implicito", "ccl_desvio_vs_mediana", "ret_1m",
                "ret_3m", "ret_12m", "mom_12_1", "vs_ma200", "rsi14", "vol_3m",
                "dist_max_52s", "puntaje_tendencia", "ranking_momentum", "dato_sospechoso", "ratio_fuente", "ratio_revisar"] if c in ced2]]
        cr = universe.crypto(S)
        out["cripto_total"] = int(len(cr))
        out["cripto"] = cr[cr["liquido"]].head(60)
        fi = universe.argentina_fixed_income()
        out["renta_fija_ar"] = {k: v.head(200) for k, v in fi.items()}
        out["acciones_ar"] = universe.argentina_stocks()
        out["dolares"] = fetch.dolares()
        _write("universo", out)
    step("universo", operable)

    # ---------------------------------------------------------- macro
    def macro_panel():
        rows = []
        for s, label in fetch.FRED_SERIES.items():
            if s not in macro:
                continue
            x = macro[s].dropna()
            if x.empty:
                continue
            last = x.iloc[-1]
            ago = lambda d: x[x.index <= x.index[-1] - pd.Timedelta(days=d)]
            rows.append({
                "serie": s, "nombre": label, "valor": float(last), "fecha": str(x.index[-1].date()),
                "cambio_1m": float(last - ago(30).iloc[-1]) if len(ago(30)) else None,
                "cambio_12m": float(last - ago(365).iloc[-1]) if len(ago(365)) else None,
                "percentil_10a": float((x.iloc[-2520:] <= last).mean()),
            })
        cpi = macro.get("CPIAUCSL")
        infl = None
        if cpi is not None and cpi.dropna().shape[0] > 13:
            c = cpi.dropna()
            infl = float(c.iloc[-1] / c.iloc[-13] - 1)
        _write("macro", {"series": rows, "inflacion_interanual_eeuu": infl,
                         "historia": {s: wk_series(macro[s].dropna(), 260)
                                      for s in ["T10Y2Y", "T10Y3M", "BAMLH0A0HYM2", "VIXCLS",
                                                "DGS10", "NFCI"] if s in macro}})
    step("macro", macro_panel)

    # ---------------------------------------------------------- cartera y riesgo
    def portfolio_risk():
        w, real = portfolio_weights()
        names = [a for a in w if a in wret]
        wv = np.array([w[a] for a in names])
        R = wret[names].dropna()
        port = (R * wv).sum(axis=1)
        dret = px[names].pct_change(fill_method=None).dropna()
        cov = R.cov().values * 52
        out = {
            "pesos": w, "pesos_reales": real,
            "rendimiento_5a": metrics.performance(port.iloc[-260:]),
            "rendimiento_spy_5a": metrics.performance(wret["SPY"].dropna().iloc[-260:]),
            "var_cvar_semanal": metrics.var_cvar(port.iloc[-520:]),
            "contribucion_riesgo": dict(zip(names, metrics.risk_contributions(wv, cov).round(4))),
            "vol_anual_cartera": float(np.sqrt(wv @ cov @ wv)),
            "estres": montecarlo.stress_tests(px, w),
            "garch": {},
        }
        for a in names:
            try:
                out["garch"][a] = metrics.garch_forecast(dret[a])
            except Exception as e:
                out["garch"][a] = {"error": str(e)}
        if "mkt_model" in ctx:
            m, pr = ctx["mkt_model"], ctx["mkt_probs"]
            mc = montecarlo.regime_bootstrap(
                R, pr, m.fit_.transmat, pr.iloc[-1].values, wv,
                horizon=S["montecarlo"]["horizonte_semanas"],
                n_sims=S["montecarlo"]["simulaciones"], seed=S["montecarlo"]["semilla"],
                dd_limit=S["perfil"]["caida_maxima_tolerada"])
            out["montecarlo"] = mc
            # ¿qué cartera respeta el límite? optimización condicional al régimen
            out["propuesta"] = propose(ctx, w, S)
        _write("cartera", out)
    step("cartera", portfolio_risk)

    # ---------------------------------------------------------- backtest (semanal)
    if weekly:
        step("backtest", lambda: _write("backtest", backtest(px, macro, wret, S)))

    fetch.write_log(OUT / "fuentes.json")
    _write("meta", {"estado": status, "generado": pd.Timestamp.now('UTC').isoformat(),
                    "corrida": "semanal" if weekly else "diaria",
                    "calidad_datos": {"antes_de_limpiar": ctx.get("calidad_antes"),
                                      "despues": ctx.get("calidad_despues")},
                    "ultimo_dato_mercado": str(px.index[-1].date())})


def wk_series(s: pd.Series, n: int) -> dict:
    w = s.resample("W-FRI").last().dropna().iloc[-n:]
    return {"fechas": [str(d.date()) for d in w.index], "valores": w.round(4).tolist()}


def _asset_costs(names, S):
    c = S["costos"]
    return np.array([0.0 if a == "BIL" else
                     c["binance_spot"] if a == "BTC" else
                     c["bullmarket_cedear"] + c["spread_cedear_estimado"] for a in names])


def propose(ctx, w_now: dict, S) -> dict:
    """Cartera objetivo para la próxima semana: Black-Litterman partiendo de tu cartera
    actual, con opiniones condicionales al régimen pronosticado, costos y límite de caída."""
    m, pr, cs = ctx["mkt_model"], ctx["mkt_probs"], ctx["mkt_cs"]
    names = [a for a in ALLOC_ASSETS if a in ctx["wret"]]
    N = len(names)
    p1 = pr.iloc[-1].values @ m.fit_.transmat
    mu, cov, n_eff = regime_mixture(p1, cs, m.fit_.names, N)
    w0 = np.array([w_now.get(a, 0.0) for a in names])
    w_prior = w0 if w0.sum() > 0 else np.eye(N)[names.index("SPY")]
    costs = _asset_costs(names, S)
    caps = _caps(names)
    max_vol = S["perfil"]["caida_maxima_tolerada"] / 1.75
    res = bl_regime_target(mu, cov, n_eff, w_prior, w0, costs, caps, max_vol=max_vol)
    target = res["w"]
    final = opt.apply_band(target, w0, S["rebalanceo"]["banda_absoluta"], caps)
    hrp_w = opt.hrp(pd.DataFrame(cov, index=names, columns=names))
    return {
        "activos": names, "actual": w0.round(4).tolist(), "objetivo": target.round(4).tolist(),
        "recomendado_tras_banda": final.round(4).tolist(),
        "hrp_referencia": hrp_w.round(4).tolist(),
        "opiniones_regimen_retorno_anual": res["mu_reg"].round(4).tolist(),
        "estadistico_t": res["t"].round(2).tolist(),
        "confianza_opinion": res["conf"].round(3).tolist(),
        "retorno_posterior_anual": res["mu_post"].round(4).tolist(),
        "muestra_efectiva_semanas": round(float(n_eff), 1),
        "retorno_esperado_anual": float(final @ res["mu_post"]),
        "vol_esperada_anual": float(np.sqrt(final @ cov @ final)),
        "vol_maxima_permitida": max_vol,
        "probabilidades_regimen_proxima_semana": dict(zip(m.fit_.names, p1.round(4))),
        "costo_estimado_rebalanceo": float(np.abs(final - w0) @ costs),
        "metodo": "Black-Litterman: prior = cartera actual; opiniones = retorno esperado por "
                  "régimen con confianza según estadístico t; media-varianza con costos, "
                  "topes y volatilidad máxima.",
    }


def _caps(names):
    return np.array([0.25 if a == "BTC" else 1.0 if a in ("SPY", "BIL") else 0.40
                     for a in names])


def backtest(px, macro, wret, S) -> dict:
    names = [a for a in ALLOC_ASSETS if a in wret]
    R = wret[names].loc[S["backtest"]["inicio"]:]
    R = R.loc[R["SPY"].first_valid_index():]
    F = market_features(px, macro)
    costs = _asset_costs(names, S)
    caps = _caps(names)
    # el backtest arranca antes para tener 5 años de entrenamiento
    Rf = wret[names].loc[F.index[0]:]
    res = wf.regime_strategy(Rf, F, costs, caps,
                             min_train=S["backtest"]["ventana_entrenamiento_min_semanas"],
                             refit=S["regimenes"]["reentrenar_cada_semanas"],
                             band=S["rebalanceo"]["banda_absoluta"],
                             max_vol=S["perfil"]["caida_maxima_tolerada"] / 1.75,
                             prior=np.eye(len(names))[names.index("SPY")])
    c = S["costos"]
    cost_ced = c["bullmarket_cedear"] + c["spread_cedear_estimado"]
    rf = macro["DFF"].resample("W-FRI").last().ffill() / 100 / 52 if "DFF" in macro else None
    strategies = {
        "Buy & hold SPY": wf.buy_hold(wret["SPY"]),
        "Actual 85/15 SPY-BTC": wf.static_mix(wret, {"SPY": 0.855, "BTC": 0.145},
                                              {"SPY": cost_ced, "BTC": c["binance_spot"]}),
        "Tendencia 200d": wf.trend_200(px["SPY"], wret["SPY"], wret["BIL"], cost_ced),
        "Momentum dual": wf.dual_momentum(wret, ["SPY", "EEM", "GLD"], "BIL", "BIL", cost_ced),
        "Regímenes de Markov": res["ret"],
    }
    cmp = wf.compare(strategies, rf)
    w = res["weights"]
    yr = (1 + wret[names].fillna(0)).groupby(wret.index.year).prod() - 1
    cmp["retorno_anual_por_activo"] = {a: {int(k): round(float(v), 4) for k, v in yr[a].items()}
                                       for a in names}
    cmp["inicio_datos_por_activo"] = {a: str(wret[a].first_valid_index().date()) for a in names}
    return {**cmp, "pesos_estrategia_regimenes": {
        "fechas": [str(d.date()) for d in w.index], "activos": list(w.columns),
        "pesos": w.round(4).values.tolist()},
        "regimen_en_cada_decision": res["regime"].tolist(),
        "rotacion_anual_promedio": float(w.diff().abs().sum(axis=1).mean() * 52 / 2),
        "supuestos": {"costos": c, "banda": S["rebalanceo"]["banda_absoluta"],
                      "topes": dict(zip(names, _caps(names).tolist())),
                      "entrenamiento_inicial_semanas": S["backtest"]["ventana_entrenamiento_min_semanas"],
                      "reentrenamiento_semanas": S["regimenes"]["reentrenar_cada_semanas"]}}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--weekly", action="store_true")
    run(weekly=ap.parse_args().weekly)
