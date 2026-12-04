"""Convierte los JSON del motor (docs/data) en tablas planas para el dashboard (docs/dash).

Cada archivo es {"rows": [...], "meta": [...]}: una fila por registro, columnas simples,
así cada número del dashboard puede señalar la fila exacta de la que salió.
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "docs" / "data"
DST = ROOT / "docs" / "dash"


def L(name):
    p = SRC / f"{name}.json"
    return json.loads(p.read_text()) if p.exists() else None


def put(name, rows, meta=None):
    DST.mkdir(parents=True, exist_ok=True)
    (DST / f"{name}.json").write_text(json.dumps({"rows": rows, "meta": meta or []},
                                                 ensure_ascii=False))


def regimes():
    rows, trans, hist, emp = [], [], [], []
    for modelo, f in (("Mercado", "regimen_mercado"), ("BTC", "regimen_btc")):
        d = L(f)
        if not d:
            continue
        r = d["resumen"]
        cur = r["regimen_actual"]
        for i, e in enumerate(r["estados"]):
            rows.append({
                "modelo": modelo, "orden": i, "estado": e, "es_actual": e == cur,
                "prob_hoy": r["probabilidades_hoy"][i],
                "prob_1s": r["pronostico"]["1s"][i], "prob_4s": r["pronostico"]["4s"][i],
                "prob_13s": r["pronostico"]["13s"][i], "prob_26s": r["pronostico"]["26s"][i],
                "duracion_semanas": r["duracion_esperada_semanas"][i],
                "prob_largo_plazo": r["distribucion_largo_plazo"][i],
                "semanas_en_regimen": r["semanas_en_regimen"] if e == cur else None,
                "fecha": r["fecha"],
            })
            for j, e2 in enumerate(r["estados"]):
                trans.append({"modelo": modelo, "desde": e, "hacia": e2, "i": i, "j": j,
                              "prob": r["matriz_transicion"][i][j]})
        h = d["historia"]
        px = d.get("spy_historia") or d.get("btc_historia")
        pmap = dict(zip(px["fechas"], px["valores"])) if px else {}
        for k, fecha in enumerate(h["fechas"]):
            row = {"modelo": modelo, "fecha": fecha, "precio": pmap.get(fecha)}
            for i, e in enumerate(r["estados"]):
                row[f"p{i}"] = h["probs"][k][i]
            hist.append(row)
        mk = d.get("markov_empirico_spy") or d.get("markov_empirico_btc")
        if mk:
            for i, a in enumerate(mk["estados"]):
                for j, b in enumerate(mk["estados"]):
                    emp.append({"modelo": modelo, "desde": a, "hacia": b, "i": i, "j": j,
                                "prob": mk["matriz_transicion"][i][j],
                                "casos": mk["conteos"][i][j],
                                "es_actual": a == mk["estado_actual"]})
    put("regimenes", rows, [{"label": "Método", "value": "HMM gaussiano, n de estados por BIC, "
                             "probabilidades filtradas (sin mirar el futuro)"}])
    put("transiciones", trans)
    put("regimen_historia", hist)
    put("markov_empirico", emp, [{"label": "Método", "value": "Quintiles de retorno semanal; "
                                  "frecuencia de la semana siguiente"}])


def portfolio():
    c = L("cartera")
    if not c:
        return
    p = c["propuesta"]
    mc = c["montecarlo"]
    rows = []
    for i, a in enumerate(p["activos"]):
        rows.append({
            "activo": a, "actual": p["actual"][i], "objetivo": p["objetivo"][i],
            "recomendado": p["recomendado_tras_banda"][i],
            "cambio": round(p["recomendado_tras_banda"][i] - p["actual"][i], 4),
            "opinion_regimen": p["opiniones_regimen_retorno_anual"][i],
            "t": p["estadistico_t"][i], "confianza": p["confianza_opinion"][i],
            "retorno_posterior": p["retorno_posterior_anual"][i],
            "hrp": p["hrp_referencia"][i],
            "contribucion_riesgo": c["contribucion_riesgo"].get(a),
        })
    put("propuesta", rows, [{"label": "Método", "value": p["metodo"]}])
    r5, s5 = c["rendimiento_5a"], c["rendimiento_spy_5a"]
    g = c.get("garch", {})
    kpi = {
        "vol_anual": c["vol_anual_cartera"],
        "prob_caida_35": mc.get("prob_caida_mayor_35"),
        "ret12_p5": mc["retorno_percentiles"]["p5"], "ret12_p50": mc["retorno_percentiles"]["p50"],
        "ret12_p95": mc["retorno_percentiles"]["p95"], "prob_perdida_12m": mc["prob_perdida"],
        "caida12_p50": mc["max_caida_percentiles"]["p50"],
        "caida12_p5": mc["max_caida_percentiles"]["p5"],
        "cagr_5a": r5["cagr"], "sharpe_5a": r5["sharpe"], "max_caida_5a": r5["max_caida"],
        "caida_actual": r5["caida_actual"],
        "spy_cagr_5a": s5["cagr"], "spy_sharpe_5a": s5["sharpe"], "spy_max_caida_5a": s5["max_caida"],
        "var95_semanal": c["var_cvar_semanal"]["var_historico"],
        "cvar95_semanal": c["var_cvar_semanal"]["cvar_historico"],
        "vol_esperada_propuesta": p["vol_esperada_anual"],
        "ret_esperado_propuesta": p["retorno_esperado_anual"],
        "costo_rebalanceo": p["costo_estimado_rebalanceo"],
        "vol_spy_garch_21d": g.get("SPY", {}).get("vol_pronostico_21d_anual"),
        "vol_btc_garch_21d": g.get("BTC", {}).get("vol_pronostico_21d_anual"),
        "vol_btc_garch_63d": g.get("BTC", {}).get("vol_pronostico_63d_anual"),
        "pesos_reales": c["pesos_reales"],
    }
    put("cartera_kpi", [kpi])
    ab = mc["abanico"]
    put("montecarlo", [{"semana": k + 1, **{q: ab[q][k] for q in ab}}
                       for k in range(len(ab["p50"]))],
        [{"label": "Simulaciones", "value": str(mc["simulaciones"])},
         {"label": "Método", "value": "Camino de regímenes por matriz de transición + "
                                      "bootstrap de semanas reales del régimen"}])
    put("estres", [{"escenario": s["escenario"], "desde": s["desde"], "hasta": s["hasta"],
                    "cartera": s["cartera"], "spy": s["por_activo"].get("SPY"),
                    "btc": s["por_activo"].get("BTC"),
                    "sin_datos": ", ".join(s["sin_datos"])} for s in c["estres"]])


def backtest():
    b = L("backtest")
    if not b:
        return
    curves, summ = [], []
    names = list(b["estrategias"])
    for k, f in enumerate(b["fechas"]):
        row = {"fecha": f}
        for i, n in enumerate(names):
            row[f"s{i}"] = b["estrategias"][n]["curva"][k]
        curves.append(row)
    for i, n in enumerate(names):
        v = b["estrategias"][n]
        summ.append({"estrategia": n, "serie": f"s{i}", "cagr": v["cagr"], "vol": v["vol"],
                     "sharpe": v["sharpe"], "max_caida": v["max_caida"], "calmar": v["calmar"],
                     "pct_semanas_positivas": v["pct_periodos_positivos"],
                     "final": v["curva"][-1]})
    put("backtest_curvas", curves)
    put("backtest_resumen", summ, [{"label": "Período", "value": f"{b['fechas'][0]} a {b['fechas'][-1]}"},
                                   {"label": "Supuestos", "value": json.dumps(b["supuestos"], ensure_ascii=False)}])


def universe():
    u = L("universo")
    if not u:
        return
    ced = [r for r in u.get("cedears", [])]
    put("cedears", ced, [{"label": "CEDEARs listados", "value": str(u.get("cedears_total"))},
                         {"label": "CCL implícito mediano", "value": str(round(u.get("ccl_implicito_mediana") or 0, 2))}])
    put("cripto", [{"par": r["symbol"], "activo": r["base"], "precio": r["lastPrice"],
                    "cambio_24h": r["priceChangePercent"] / 100, "volumen_24h_usd": r["quoteVolume"]}
                   for r in u.get("cripto", [])])
    t = L("tecnico_core")
    if t:
        put("tecnico_core", t)


def macro():
    m = L("macro")
    if m:
        put("macro", m["series"])


def meta():
    m = L("meta")
    if m:
        put("estado", [{"generado": m["generado"], "ultimo_dato_mercado": m["ultimo_dato_mercado"],
                        "corrida": m["corrida"],
                        "etapas_ok": sum(v == "ok" for v in m["estado"].values()),
                        "etapas": len(m["estado"])}])


def run():
    for f in (regimes, portfolio, backtest, universe, macro, meta):
        f()


if __name__ == "__main__":
    run()
