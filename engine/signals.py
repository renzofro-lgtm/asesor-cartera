"""Señales técnicas por activo (agente técnico).

Cada señal se reporta con su valor crudo y su lectura, nunca solo como "comprar/vender".
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def rsi(px: pd.Series, n: int = 14) -> float:
    d = px.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    rs = up / dn
    return float(100 - 100 / (1 + rs.iloc[-1]))


def technical_table(px: pd.DataFrame, periods: int = 252) -> pd.DataFrame:
    rows = []
    for t in px.columns:
        s = px[t].dropna()
        if len(s) < 260:
            continue
        last = s.iloc[-1]
        ma50, ma200 = s.rolling(50).mean().iloc[-1], s.rolling(200).mean().iloc[-1]
        r = np.log(s).diff()
        mom_12_1 = s.iloc[-21] / s.iloc[-252] - 1          # momentum 12-1 (excluye el último mes)
        vol63 = r.iloc[-63:].std() * np.sqrt(periods)
        hi = s.iloc[-252:].max()
        score = (np.sign(last / ma200 - 1) + np.sign(ma50 / ma200 - 1)
                 + np.sign(mom_12_1)) / 3                    # -1 a +1
        rows.append({
            "activo": t, "precio": float(last),
            "ret_1m": float(s.iloc[-1] / s.iloc[-22] - 1),
            "ret_3m": float(s.iloc[-1] / s.iloc[-64] - 1),
            "ret_12m": float(s.iloc[-1] / s.iloc[-253] - 1),
            "mom_12_1": float(mom_12_1),
            "vs_ma200": float(last / ma200 - 1),
            "cruce_50_200": "dorado" if ma50 > ma200 else "de la muerte",
            "rsi14": rsi(s),
            "vol_3m": float(vol63),
            "dist_max_52s": float(last / hi - 1),
            "mom_ajustado_vol": float(mom_12_1 / vol63) if vol63 > 0 else None,
            "puntaje_tendencia": float(score),
            "dato_sospechoso": bool((r.iloc[-300:].abs() > 0.4).any()),
        })
    df = pd.DataFrame(rows)
    if not df.empty:
        ok = ~df["dato_sospechoso"]
        df["ranking_momentum"] = df.loc[ok, "mom_ajustado_vol"].rank(ascending=False)
    return df.sort_values("ranking_momentum", na_position="last") if not df.empty else df
