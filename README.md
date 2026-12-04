# Asesor de cartera

Motor cuantitativo que analiza todo lo operable en **Bull Market (BYMA)** y **Binance**
y alimenta un dashboard de decisiones. Meta: mejor rendimiento ajustado por riesgo que
el buy & hold del SPY, respetando una caída máxima tolerada del 35%.

## Cómo funciona

```
GitHub Actions (gratis, corre solo)
  ├─ diario 18:40 ART ── engine.pipeline ──> docs/data/*.json
  └─ sábado ──────────── engine.pipeline --weekly (agrega backtest walk-forward)
                                   │
Dashboard  <── lee los JSON ───────┘
Jefe (Claude, tareas programadas) ── informe semanal y mensual con razonamiento
```

## Módulos ("agentes de cálculo")

| Módulo | Qué hace |
|---|---|
| `engine/data/fetch.py` | Fuentes gratis: yfinance, FRED, Binance, data912 (BYMA), DolarApi, Fama-French |
| `engine/data/universe.py` | Universo operable dinámico: todos los CEDEARs, acciones AR, bonos, ONs, letras, cripto spot. Ratio y CCL implícito por CEDEAR |
| `engine/models/regime.py` | HMM multivariable (mercado y BTC), matriz de transición, duración esperada, pronóstico a 1/4/13/26 semanas, estadísticas por régimen, cadena de Markov empírica |
| `engine/signals.py` | Tendencia, momentum 12-1, RSI, volatilidad, ranking ajustado por riesgo |
| `engine/risk/metrics.py` | Rendimiento, drawdown, VaR/CVaR (histórico, normal, Cornish-Fisher), GJR-GARCH-t, contribución al riesgo |
| `engine/risk/montecarlo.py` | Monte Carlo con cambio de régimen y bootstrap condicional, escenarios de estrés |
| `engine/portfolio/optimize.py` | HRP, mínimo CVaR (LP), Black-Litterman, media-varianza con costos y bandas |
| `engine/backtest/walkforward.py` | Backtest sin sesgo de anticipación, con costos, contra 4 estrategias de referencia |

## Configuración

- `config/settings.yaml`: perfil de riesgo, costos, bandas, filtros de liquidez.
- Secreto `PORTFOLIO_JSON` en GitHub (Settings → Secrets → Actions), por ejemplo
  `{"SPY": 0.855, "BTC": 0.145}`. Solo porcentajes; el repositorio nunca guarda montos.

## Tests

```
pip install -r requirements.txt
python -m pytest -q
```

Los tests usan datos sintéticos con regímenes conocidos: verifican que el HMM los
recupera, que el filtro no mira el futuro, que los costos frenan trades marginales y
que el pipeline completo corre de punta a punta.

Esto es una herramienta de análisis, no asesoramiento financiero profesional.
