"""Control de calidad de datos: saltos imposibles, huecos y series congeladas.

Un precio mal ajustado por un split o un error de la fuente puede generar un "retorno"
de -50% en un día que nunca existió y contaminar regímenes, backtest y riesgo.
"""
from __future__ import annotations

import pandas as pd

THRESH = {"default": 0.25, "BTC": 0.45, "crypto": 0.45}


def check_prices(px: pd.DataFrame, crypto_cols=("BTC",)) -> dict:
    out = {}
    r = px.pct_change(fill_method=None)
    for c in px.columns:
        s = r[c].dropna()
        if s.empty:
            out[c] = {"problemas": ["sin datos"]}
            continue
        th = THRESH["crypto"] if c in crypto_cols else THRESH["default"]
        jumps = s[s.abs() > th]
        stale = (px[c].dropna().diff() == 0).rolling(10).sum().max()
        probs = []
        if len(jumps):
            probs.append({"saltos": {str(d.date()): round(float(v), 4) for d, v in jumps.items()}})
        if stale >= 10:
            probs.append("precio congelado 10+ días")
        out[c] = {"inicio": str(px[c].first_valid_index().date()), "problemas": probs}
    return {k: v for k, v in out.items() if v["problemas"]} | {
        "_resumen": {"series": len(px.columns),
                     "con_problemas": sum(1 for v in out.values() if v["problemas"])}}


def clean_jumps(px: pd.DataFrame, crypto_cols=("BTC",)) -> pd.DataFrame:
    """Neutraliza saltos de un día que se revierten al siguiente (errores de dato típicos):
    reemplaza ese precio por el anterior. Saltos que persisten (reales) no se tocan."""
    px = px.copy()
    for c in px.columns:
        th = THRESH["crypto"] if c in crypto_cols else THRESH["default"]
        s = px[c]
        r = s.pct_change(fill_method=None)
        bad = (r.abs() > th) & (r.shift(-1).abs() > th * 0.8) & (r * r.shift(-1) < 0)
        px.loc[bad, c] = None
        px[c] = px[c].ffill(limit=1).where(s.notna() | bad)
    return px
