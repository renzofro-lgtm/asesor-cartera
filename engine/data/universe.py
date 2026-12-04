"""Universo operable: todo lo que se puede comprar en Bull Market (BYMA) y en Binance spot.

No hay lista fija: se arma cada día desde los listados en vivo y se filtra por liquidez.
"""
from __future__ import annotations

import re

import numpy as np
import pandas as pd

from . import fetch

# Símbolo BYMA -> ticker de Yahoo del subyacente, cuando difieren.
# Los que no estén mapeados quedan con ratio NaN y se reportan para revisión.
BYMA_TO_US = {"BRKB": "BRK-B", "BRKA": "BRK-A"}


def _split_species(symbols: pd.Series) -> pd.DataFrame:
    """CEDEARs cotizan en ARS (AAPL), USD MEP (AAPLD) y USD cable (AAPLC)."""
    s = set(symbols)
    rows = []
    for sym in symbols:
        m = re.fullmatch(r"(.+?)([DC])", sym)
        # X+D / X+C son especies en dólares solo si existen X, XD y XC a la vez
        # (evita confundir BBD = Banco Bradesco con "BB en dólares")
        if m and m.group(1) in s and m.group(1) + "D" in s and m.group(1) + "C" in s:
            rows.append((sym, m.group(1), "USD_MEP" if m.group(2) == "D" else "USD_CABLE"))
        else:
            rows.append((sym, sym, "ARS"))
    return pd.DataFrame(rows, columns=["symbol", "base", "species"])


def cedears(settings: dict) -> pd.DataFrame:
    """Una fila por CEDEAR con precios en las tres monedas, volumen y spread."""
    raw = fetch.data912_live("arg_cedears")
    if raw.empty:
        return raw
    sp = _split_species(raw["symbol"])
    raw = raw.merge(sp, on="symbol")
    piv = raw.pivot_table(index="base", columns="species",
                          values=["c", "px_bid", "px_ask", "v"], aggfunc="first")
    piv.columns = [f"{a}_{b}" for a, b in piv.columns]
    out = piv.reset_index().rename(columns={"base": "byma"})
    out["us_ticker"] = out["byma"].map(lambda b: BYMA_TO_US.get(b, b))
    # spread relativo en la especie en pesos (la más líquida)
    mid = (out.get("px_bid_ARS") + out.get("px_ask_ARS")) / 2
    out["spread_rel"] = ((out.get("px_ask_ARS") - out.get("px_bid_ARS")) / mid).where(mid > 0)
    out["volumen_ars"] = out.get("v_ARS", np.nan) * out.get("c_ARS", np.nan)
    out["liquido"] = out["volumen_ars"] >= settings["universo"]["cedear_volumen_min_ars"]
    return out


def infer_ratio_and_ccl(ced: pd.DataFrame, us_last: pd.Series) -> pd.DataFrame:
    """Ratio de conversión y CCL implícito de cada CEDEAR.

    ratio ≈ precio_subyacente_USD / precio_CEDEAR_cable (se redondea al entero más
    cercano si el error es < 4%). CCL implícito = precio_ARS * ratio / precio_subyacente.
    Un CCL implícito por debajo de la mediana = ese CEDEAR está relativamente "barato".
    """
    df = ced.copy()
    df["us_px"] = df["us_ticker"].map(us_last)
    est = df["us_px"] / df.get("c_USD_CABLE")
    snap = est.round()
    ok = (snap >= 1) & ((est / snap - 1).abs() < 0.04)
    df["ratio"] = snap.where(ok)
    df["ratio_fuente"] = np.where(ok, "cable", None)
    med = (df["c_ARS"] * df["ratio"] / df["us_px"]).median()
    # segunda pasada: sin especie cable, se estima con el precio en pesos y el CCL mediano
    est2 = df["us_px"] * med / df["c_ARS"]
    snap2 = est2.round()
    ok2 = df["ratio"].isna() & (snap2 >= 1) & ((est2 / snap2 - 1).abs() < 0.06)
    df.loc[ok2, "ratio"] = snap2[ok2]
    df.loc[ok2, "ratio_fuente"] = "pesos+CCL"
    df["ccl_implicito"] = df["c_ARS"] * df["ratio"] / df["us_px"]
    med = df.loc[df["liquido"], "ccl_implicito"].median()
    dev = df["ccl_implicito"] / med - 1
    # un desvío > 25% casi siempre es un ratio mal inferido (split, cambio de ratio), no
    # una oportunidad: se marca para revisión y no entra en el ranking
    df["ratio_revisar"] = dev.abs() > 0.25
    df["ccl_desvio_vs_mediana"] = dev.where(~df["ratio_revisar"])
    return df


def crypto(settings: dict) -> pd.DataFrame:
    """Pares spot USDT líquidos, sin stablecoins."""
    uni = fetch.binance_universe("USDT")
    t24 = fetch.binance_24h()[["symbol", "lastPrice", "priceChangePercent", "quoteVolume"]]
    df = uni.merge(t24, on="symbol")
    excl = set(settings["universo"]["cripto_excluir"])
    df = df[~df["base"].isin(excl)]
    df["liquido"] = df["quoteVolume"] >= settings["universo"]["cripto_volumen_min_usd"]
    return df.sort_values("quoteVolume", ascending=False).reset_index(drop=True)


def argentina_fixed_income() -> dict[str, pd.DataFrame]:
    return {k: fetch.data912_live(k) for k in ("arg_bonds", "arg_notes", "arg_corp")}


def argentina_stocks() -> pd.DataFrame:
    return fetch.data912_live("arg_stocks")
