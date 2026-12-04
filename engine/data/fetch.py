"""Capa de datos: solo fuentes gratuitas y sin API key.

Cada función devuelve datos limpios (pandas) y registra la fuente, para que
cada número del dashboard pueda decir de dónde salió.

Fuentes:
- yfinance ............ precios ajustados de activos de EE. UU. (subyacentes de CEDEARs), VIX, BTC-USD
- FRED (fredgraph.csv)  macro: tasas, curva, spreads de crédito, inflación (sin key)
- Binance (data-api.binance.vision) universo spot + velas diarias. Se usa el espejo
  público de datos porque api.binance.com bloquea IPs de EE. UU. (los runners de GitHub)
- data912 ............. mercado argentino en vivo: CEDEARs, acciones, bonos, ONs, letras, MEP/CCL
- DolarApi ............ cotizaciones de dólar (oficial, MEP, CCL, cripto)
- Ken French Library .. factores Fama-French diarios
"""
from __future__ import annotations

import io
import json
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd
import requests

CACHE_DIR = Path(__file__).resolve().parents[2] / ".cache"
UA = {"User-Agent": "asesor-cartera/1.0 (research; github actions)"}

SOURCES: dict[str, str] = {
    "yfinance": "Yahoo Finance vía yfinance (precios ajustados por dividendos y splits)",
    "fred": "FRED, Federal Reserve Bank of St. Louis",
    "binance": "Binance, API pública de datos de mercado",
    "data912": "data912.com, mercado argentino (BYMA) en vivo",
    "dolarapi": "dolarapi.com",
    "french": "Kenneth R. French Data Library",
}


@dataclass
class FetchLog:
    """Registro de qué se pidió, a qué fuente y si funcionó."""
    entries: list[dict] = field(default_factory=list)

    def add(self, source: str, what: str, ok: bool, detail: str = ""):
        self.entries.append({"source": source, "what": what, "ok": ok, "detail": detail,
                             "ts": pd.Timestamp.now('UTC').isoformat()})


LOG = FetchLog()


def _get(url: str, *, params=None, timeout=30, retries=3, as_json=False):
    last = None
    for i in range(retries):
        try:
            r = requests.get(url, params=params, headers=UA, timeout=timeout)
            if r.status_code == 200:
                return r.json() if as_json else r
            last = f"HTTP {r.status_code}"
        except requests.RequestException as e:  # red caída, timeout
            last = str(e)
        time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"{url}: {last}")


def _cached(name: str, max_age_h: float, loader):
    """Caché en disco para no castigar las fuentes gratuitas."""
    CACHE_DIR.mkdir(exist_ok=True)
    p = CACHE_DIR / f"{name}.pkl"
    if p.exists() and (time.time() - p.stat().st_mtime) < max_age_h * 3600:
        return pd.read_pickle(p)
    obj = loader()
    pd.to_pickle(obj, p)
    return obj


# ---------------------------------------------------------------- EE. UU.
def yf_close(tickers: list[str], start: str = "2005-01-01") -> pd.DataFrame:
    """Cierres ajustados diarios. Columnas = tickers."""
    import yfinance as yf

    def load():
        df = yf.download(tickers, start=start, auto_adjust=True, progress=False,
                         group_by="column", threads=True)
        close = df["Close"] if isinstance(df.columns, pd.MultiIndex) else df[["Close"]]
        if not isinstance(df.columns, pd.MultiIndex):
            close.columns = tickers
        return close.dropna(how="all")

    key = "yf_" + "_".join(sorted(tickers))[:120] + f"_{start}"
    try:
        out = _cached(key, 6, load)
        missing = [t for t in tickers if t not in out.columns or out[t].dropna().empty]
        LOG.add("yfinance", f"{len(tickers)} tickers", True,
                f"sin datos: {missing}" if missing else "")
        return out
    except Exception as e:
        LOG.add("yfinance", f"{len(tickers)} tickers", False, str(e))
        raise


# ---------------------------------------------------------------- Macro
FRED_SERIES = {
    "DGS10": "Bono EE. UU. 10 años (%)",
    "DGS2": "Bono EE. UU. 2 años (%)",
    "T10Y2Y": "Pendiente curva 10a-2a (pp)",
    "T10Y3M": "Pendiente curva 10a-3m (pp)",
    "BAMLH0A0HYM2": "Spread high yield EE. UU. (pp)",
    "BAMLC0A0CM": "Spread grado de inversión EE. UU. (pp)",
    "DFF": "Tasa Fed Funds efectiva (%)",
    "T10YIE": "Inflación implícita 10 años (%)",
    "DTWEXBGS": "Índice dólar amplio",
    "VIXCLS": "VIX",
    "NFCI": "Índice de condiciones financieras Chicago Fed",
    "ICSA": "Pedidos iniciales de desempleo",
    "UNRATE": "Desempleo EE. UU. (%)",
    "CPIAUCSL": "IPC EE. UU. (índice)",
}


def fred(series: list[str] | None = None, start: str = "2000-01-01") -> pd.DataFrame:
    series = series or list(FRED_SERIES)
    frames = {}
    for s in series:
        try:
            r = _cached(f"fred_{s}", 12, lambda s=s: _get(
                "https://fred.stlouisfed.org/graph/fredgraph.csv", params={"id": s}).text)
            df = pd.read_csv(io.StringIO(r))
            df.columns = ["date", s]
            df["date"] = pd.to_datetime(df["date"])
            frames[s] = pd.to_numeric(df.set_index("date")[s], errors="coerce")
            LOG.add("fred", s, True)
        except Exception as e:
            LOG.add("fred", s, False, str(e))
    out = pd.DataFrame(frames)
    return out[out.index >= start]


# ---------------------------------------------------------------- Cripto
BINANCE = "https://data-api.binance.vision/api/v3"


def binance_universe(quote: str = "USDT") -> pd.DataFrame:
    """Todos los pares spot operables contra `quote`."""
    info = _cached("binance_exinfo", 24, lambda: _get(f"{BINANCE}/exchangeInfo", as_json=True))
    rows = [{"symbol": s["symbol"], "base": s["baseAsset"], "quote": s["quoteAsset"]}
            for s in info["symbols"] if s["status"] == "TRADING" and s["quoteAsset"] == quote
            and s.get("isSpotTradingAllowed", True)]
    LOG.add("binance", f"universo {quote}", True, f"{len(rows)} pares")
    return pd.DataFrame(rows)


def binance_24h() -> pd.DataFrame:
    data = _get(f"{BINANCE}/ticker/24hr", as_json=True)
    df = pd.DataFrame(data)
    for c in ("lastPrice", "priceChangePercent", "quoteVolume"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    return df


def binance_klines(symbol: str = "BTCUSDT", start: str = "2017-08-01") -> pd.Series:
    """Cierres diarios completos (paginado de a 1000 velas)."""
    def load():
        t0 = int(pd.Timestamp(start).timestamp() * 1000)
        rows = []
        while True:
            batch = _get(f"{BINANCE}/klines", as_json=True, params={
                "symbol": symbol, "interval": "1d", "startTime": t0, "limit": 1000})
            if not batch:
                break
            rows += batch
            t0 = batch[-1][0] + 86_400_000
            if len(batch) < 1000:
                break
        s = pd.Series({pd.to_datetime(r[0], unit="ms"): float(r[4]) for r in rows}, name=symbol)
        return s
    try:
        s = _cached(f"bnc_{symbol}", 6, load)
        LOG.add("binance", f"velas {symbol}", True, f"{len(s)} días")
        return s
    except Exception as e:
        LOG.add("binance", f"velas {symbol}", False, str(e))
        raise


# ---------------------------------------------------------------- Argentina
DATA912 = "https://data912.com"
D912_KINDS = ("arg_cedears", "arg_stocks", "arg_bonds", "arg_notes", "arg_corp", "mep", "ccl")


def data912_live(kind: str) -> pd.DataFrame:
    """kind ∈ D912_KINDS. CEDEARs vienen en tres especies: AAPL (ARS), AAPLD (USD MEP), AAPLC (USD cable)."""
    assert kind in D912_KINDS, kind
    try:
        data = _get(f"{DATA912}/live/{kind}", as_json=True)
        df = pd.DataFrame(data)
        LOG.add("data912", kind, True, f"{len(df)} especies")
        return df
    except Exception as e:
        LOG.add("data912", kind, False, str(e))
        return pd.DataFrame()


def data912_history(kind: str, ticker: str) -> pd.DataFrame:
    """Histórico diario (kind: stocks | cedears | bonds)."""
    try:
        data = _get(f"{DATA912}/historical/{kind}/{ticker}", as_json=True)
        df = pd.DataFrame(data)
        df["date"] = pd.to_datetime(df["date"])
        LOG.add("data912", f"hist {kind}/{ticker}", True)
        return df.set_index("date")
    except Exception as e:
        LOG.add("data912", f"hist {kind}/{ticker}", False, str(e))
        return pd.DataFrame()


def dolares() -> pd.DataFrame:
    try:
        data = _get("https://dolarapi.com/v1/dolares", as_json=True)
        LOG.add("dolarapi", "cotizaciones", True)
        return pd.DataFrame(data)
    except Exception as e:
        LOG.add("dolarapi", "cotizaciones", False, str(e))
        return pd.DataFrame()


# ---------------------------------------------------------------- Factores
def fama_french_daily() -> pd.DataFrame:
    """5 factores + momentum, diarios, en decimales."""
    base = "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/"

    def read_zip(name):
        z = zipfile.ZipFile(io.BytesIO(_get(base + name).content))
        raw = z.read(z.namelist()[0]).decode("latin-1").splitlines()
        # La fila de encabezado de los archivos diarios empieza con coma: ",Mkt-RF,SMB,..."
        start = next(i for i, l in enumerate(raw) if l.startswith(","))
        body = [l for l in raw[start + 1:] if l.split(",")[0].strip().isdigit()
                and len(l.split(",")[0].strip()) == 8]
        header = [h.strip() for h in raw[start].split(",")]
        df = pd.read_csv(io.StringIO("\n".join(body)), header=None)
        df.columns = ["date"] + header[1:len(df.columns)]
        df["date"] = pd.to_datetime(df["date"].astype(str), format="%Y%m%d")
        return df.set_index("date") / 100

    def load():
        f5 = read_zip("F-F_Research_Data_5_Factors_2x3_daily_CSV.zip")
        mom = read_zip("F-F_Momentum_Factor_daily_CSV.zip")
        mom.columns = ["MOM"]
        return f5.join(mom, how="inner")

    try:
        out = _cached("ff5_daily", 72, load)
        LOG.add("french", "factores diarios", True, f"hasta {out.index[-1].date()}")
        return out
    except Exception as e:
        LOG.add("french", "factores diarios", False, str(e))
        return pd.DataFrame()


def write_log(path: Path):
    path.write_text(json.dumps({"sources": SOURCES, "fetches": LOG.entries}, indent=1,
                               ensure_ascii=False))
