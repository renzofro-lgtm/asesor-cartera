/* Asesor de cartera — app
   Lee los resultados del motor (data/*.json, generados por GitHub Actions) y precios en vivo
   (Binance para cripto, data912/BYMA para CEDEARs). Tus tenencias quedan solo en este equipo. */
'use strict';

d3.timeFormatDefaultLocale({ dateTime: '%A, %e de %B de %Y, %X', date: '%d/%m/%Y', time: '%H:%M:%S', periods: ['AM', 'PM'],
  days: ['domingo', 'lunes', 'martes', 'miércoles', 'jueves', 'viernes', 'sábado'], shortDays: ['dom', 'lun', 'mar', 'mié', 'jue', 'vie', 'sáb'],
  months: ['enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio', 'agosto', 'septiembre', 'octubre', 'noviembre', 'diciembre'],
  shortMonths: ['ene', 'feb', 'mar', 'abr', 'may', 'jun', 'jul', 'ago', 'sep', 'oct', 'nov', 'dic'] });
d3.formatDefaultLocale({ decimal: ',', thousands: '.', grouping: [3], currency: ['US$ ', ''] });
const MIN_TRADE_PP = 0.015, MIN_TRADE_USD = 50;   // ajustes menores no compensan la comisión

const S = { data: {}, live: { cedears: {}, crypto: {}, ok: false, at: null }, route: 'inicio', ui: {} };
const LS = 'asesor.tenencias.v1';

// ------------------------------------------------------------------ formato
const nf = (d) => new Intl.NumberFormat('es-AR', { minimumFractionDigits: d, maximumFractionDigits: d });
const usd = (v, d = 0) => v == null || isNaN(v) ? '—' : 'US$ ' + nf(d).format(v);
const pct = (v, d = 1) => v == null || isNaN(v) ? '—' : nf(d).format(v * 100) + '%';
const spct = (v, d = 1) => v == null || isNaN(v) ? '—' : (v > 0 ? '+' : v < 0 ? '−' : '') + nf(d).format(Math.abs(v * 100)) + '%';
const n = (v, d = 2) => v == null || isNaN(v) ? '—' : nf(d).format(v);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const cls = (v) => v > 0 ? 'up' : v < 0 ? 'down' : '';
const fdate = (s) => { if (!s) return '—'; const d = new Date(s.length <= 10 ? s + 'T12:00:00' : s); return d.toLocaleDateString('es-AR', { day: '2-digit', month: 'short', year: 'numeric' }); };
const $ = (sel, el = document) => el.querySelector(sel);

// ------------------------------------------------------------------ catálogo
const ASSET = {
  SPY: { name: 'S&P 500', where: 'Bull Market · CEDEAR SPY', color: '#60a5fa', kind: 'cedear' },
  QQQ: { name: 'Nasdaq 100', where: 'Bull Market · CEDEAR QQQ', color: '#a78bfa', kind: 'cedear' },
  EEM: { name: 'Mercados emergentes', where: 'Bull Market · CEDEAR EEM', color: '#f472b6', kind: 'cedear' },
  GLD: { name: 'Oro', where: 'Bull Market · CEDEAR GLD', color: '#fbbf24', kind: 'cedear' },
  IEF: { name: 'Bonos EE. UU. 7-10 años', where: 'No cotiza en Bull Market', color: '#94a3b8', kind: 'na' },
  TLT: { name: 'Bonos EE. UU. 20+ años', where: 'No cotiza en Bull Market', color: '#64748b', kind: 'na' },
  BTC: { name: 'Bitcoin', where: 'Binance', color: '#f7931a', kind: 'crypto' },
  BIL: { name: 'Liquidez en dólares', where: 'Bull Market · caución o MEP', color: '#34d399', kind: 'cash' },
};
const assetName = (a) => (ASSET[a] && ASSET[a].name) || a;
const assetColor = (a, i = 0) => (ASSET[a] && ASSET[a].color) || ['#22d3ee', '#fb923c', '#4ade80', '#e879f9'][i % 4];

// régimen -> color y explicación
function regimeStyle(name) {
  const s = String(name || '');
  if (/Crisis/.test(s)) return { c: '#f87171', bg: 'rgba(248,113,113,.14)', word: 'Tormenta' };
  if (/Estrés|Volatilidad elevada/.test(s)) return { c: '#fbbf24', bg: 'rgba(251,191,36,.14)', word: 'Turbulento' };
  if (/Calma/.test(s)) return { c: '#34d399', bg: 'rgba(52,211,153,.14)', word: 'Calmo' };
  if (/bajista|Corrección|Debilidad/.test(s)) return { c: '#fb923c', bg: 'rgba(251,146,60,.14)', word: 'Débil' };
  return { c: '#60a5fa', bg: 'rgba(96,165,250,.14)', word: 'Normal' };
}
const REGIME_TEXT = {
  'Crisis': 'Caídas fuertes con volatilidad extrema. Históricamente es cuando más se pierde, pero también cuando aparecen los mejores precios.',
  'Estrés': 'Volatilidad muy alta. El mercado está nervioso y las oscilaciones son grandes.',
  'Volatilidad elevada': 'El mercado se mueve más de lo habitual. No es una crisis, pero conviene vigilar el riesgo y no sobreexponerse.',
  'Normal': 'Condiciones habituales: volatilidad promedio y sin señales de estrés.',
  'Calma': 'Volatilidad baja y tendencia estable. Suele ser el entorno más favorable para mantener posiciones.',
};
const regimeText = (name) => { const k = Object.keys(REGIME_TEXT).find((k) => String(name).startsWith(k)); return k ? REGIME_TEXT[k] : ''; };

// ------------------------------------------------------------------ tenencias
function loadHoldings() { try { return JSON.parse(localStorage.getItem(LS)) || null; } catch { return null; } }
function saveHoldings(h) { try { localStorage.setItem(LS, JSON.stringify(h)); } catch {} }

function priceOf(sym) {
  // USD por unidad: CEDEAR en dólar MEP (especie D) o cripto en USDT
  if (sym === 'BTC' || S.live.crypto[sym]) {
    const c = S.live.crypto[sym];
    if (c) return { px: c.px, chg: c.chg, live: true };
    if (sym === 'BTC') { const h = S.data.regimen_btc && S.data.regimen_btc.btc_historia; if (h) return { px: h.valores.at(-1), chg: null, live: false }; }
  }
  const l = S.live.cedears[sym];
  if (l && l.px) return { px: l.px, chg: l.chg, live: true };
  const u = S.data.universo && S.data.universo.cedears && S.data.universo.cedears.find((r) => r.byma === sym);
  if (u && u.c_USD_MEP) return { px: u.c_USD_MEP, chg: null, live: false };
  return null;
}

function portfolio() {
  const h = loadHoldings();
  if (!h || !h.items || !h.items.length) return null;
  const rows = h.items.map((it) => {
    const p = priceOf(it.sym);
    const val = p ? p.px * it.qty : null;
    return { ...it, px: p && p.px, chg: p && p.chg, live: p && p.live, val };
  });
  const total = d3.sum(rows, (r) => r.val || 0);
  rows.forEach((r) => { r.w = total ? (r.val || 0) / total : 0; });
  const dayPnl = d3.sum(rows, (r) => r.val && r.chg != null ? r.val - r.val / (1 + r.chg) : 0);
  const allLive = rows.every((r) => r.live);
  return { rows, total, dayPnl, dayChg: total ? dayPnl / (total - dayPnl) : null, allLive };
}

// ------------------------------------------------------------------ datos
const FILES = ['meta', 'regimen_mercado', 'regimen_btc', 'cartera', 'backtest', 'universo', 'macro', 'tecnico_core'];
async function loadData() {
  const meta = await fetch('data/meta.json', { cache: 'no-store' }).then((r) => r.json());
  const v = encodeURIComponent(meta.generado || Date.now());
  const res = await Promise.allSettled(FILES.slice(1).map((f) => fetch(`data/${f}.json?v=${v}`).then((r) => r.json())));
  S.data.meta = meta;
  FILES.slice(1).forEach((f, i) => { if (res[i].status === 'fulfilled') S.data[f] = res[i].value; });
}

async function loadLive() {
  const tasks = [];
  // cripto: Binance (con espejo de respaldo)
  const syms = new Set(['BTC']);
  (loadHoldings()?.items || []).forEach((it) => { if (it.kind === 'crypto') syms.add(it.sym); });
  const pairs = [...syms].map((s) => s + 'USDT');
  const q = encodeURIComponent(JSON.stringify(pairs));
  tasks.push((async () => {
    for (const host of ['https://api.binance.com', 'https://data-api.binance.vision']) {
      try {
        const r = await fetch(`${host}/api/v3/ticker/24hr?symbols=${q}`);
        if (!r.ok) continue;
        const js = await r.json();
        js.forEach((t) => { S.live.crypto[t.symbol.replace(/USDT$/, '')] = { px: +t.lastPrice, chg: +t.priceChangePercent / 100 }; });
        return true;
      } catch {}
    }
    return false;
  })());
  // CEDEARs: data912 (BYMA en vivo); usamos la especie en dólar MEP (sufijo D)
  tasks.push((async () => {
    try {
      const r = await fetch('https://data912.com/live/arg_cedears');
      if (!r.ok) return false;
      const js = await r.json();
      const all = new Set(js.map((t) => t.symbol));
      js.forEach((t) => {
        if (/D$/.test(t.symbol) && all.has(t.symbol.slice(0, -1) + 'C') && all.has(t.symbol.slice(0, -1))) {
          const base = t.symbol.slice(0, -1);
          const px = +t.c || (+t.px_bid + +t.px_ask) / 2;
          if (px > 0) S.live.cedears[base] = { px, chg: t.pct_change != null ? +t.pct_change / 100 : null };
        }
      });
      return true;
    } catch { return false; }
  })());
  const out = await Promise.all(tasks);
  S.live.ok = out.some(Boolean);
  S.live.at = new Date();
}

function setStatus() {
  const el = $('#status'), t = $('#status-text');
  const m = S.data.meta;
  if (S.live.ok) { el.className = 'status live'; t.textContent = 'Precios en vivo · análisis del ' + fdate(m && m.ultimo_dato_mercado); }
  else { el.className = 'status stale'; t.textContent = 'Sin conexión en vivo · datos del ' + fdate(m && m.ultimo_dato_mercado); }
}

// ------------------------------------------------------------------ decisión
function decision() {
  const c = S.data.cartera; if (!c || !c.propuesta) return null;
  const p = c.propuesta;
  const pf = portfolio();
  const total = pf ? pf.total : null;
  const rows = p.activos.map((a, i) => ({
    a, actual: p.actual[i], target: p.recomendado_tras_banda[i], opinion: p.opiniones_regimen_retorno_anual[i],
    t: p.estadistico_t[i], conf: p.confianza_opinion[i], post: p.retorno_posterior_anual[i],
  }));
  rows.forEach((r) => { r.delta = r.target - r.actual; r.usd = total != null ? r.delta * total : null; });
  const moves = rows.filter((r) => Math.abs(r.delta) >= MIN_TRADE_PP && (r.usd == null || Math.abs(r.usd) >= MIN_TRADE_USD)).sort((x, y) => x.delta - y.delta);
  return { rows, moves, hold: moves.length === 0, cost: p.costo_estimado_rebalanceo, costUsd: total != null ? p.costo_estimado_rebalanceo * total : null, p, total };
}
const evidence = (t) => { const a = Math.abs(t); return a >= 2 ? { k: 'fuerte', bars: 3 } : a >= 1 ? { k: 'moderada', bars: 2 } : { k: 'débil', bars: 1 }; };
const evBars = (t) => { const e = evidence(t); return `<span class="ev" title="Evidencia ${e.k}">${[1, 2, 3].map((i) => `<i class="${i <= e.bars ? 'on' : ''}"></i>`).join('')}</span>`; };

// ------------------------------------------------------------------ tooltip
const tip = {
  show(html, e) { const t = $('#tip'); t.innerHTML = html; t.hidden = false; const w = t.offsetWidth, h = t.offsetHeight; let x = e.clientX + 14, y = e.clientY + 14; if (x + w > innerWidth - 8) x = e.clientX - w - 14; if (y + h > innerHeight - 8) y = e.clientY - h - 14; t.style.left = x + 'px'; t.style.top = y + 'px'; },
  hide() { $('#tip').hidden = true; },
};

// ------------------------------------------------------------------ gráficos
function lineChart(el, series, opt = {}) {
  // series: [{name, color, points:[{d:Date, v}] , width}]
  const W = el.clientWidth || 600, H = opt.h || 220, m = { t: 10, r: opt.r ?? 12, b: 24, l: opt.l ?? 44 };
  const all = series.flatMap((s) => s.points);
  if (!all.length) { el.innerHTML = '<div class="empty">Sin datos</div>'; return; }
  const x = d3.scaleUtc().domain(d3.extent(all, (p) => p.d)).range([m.l, W - m.r]);
  const y = (opt.log ? d3.scaleLog() : d3.scaleLinear()).domain(opt.yDomain || d3.extent(all, (p) => p.v)).range([H - m.b, m.t]);
  if (!opt.log) y.nice();
  const yTicks = opt.log ? [0.25, 0.5, 1, 2, 5, 10, 20, 50, 100].filter((t) => t >= y.domain()[0] * 0.9 && t <= y.domain()[1] * 1.1) : null;
  const svg = d3.create('svg').attr('viewBox', `0 0 ${W} ${H}`).attr('height', H).attr('role', 'img').attr('aria-label', opt.label || '');
  svg.append('g').attr('class', 'grid').attr('transform', `translate(${m.l},0)`).call((yTicks ? d3.axisLeft(y).tickValues(yTicks) : d3.axisLeft(y).ticks(4)).tickSize(-(W - m.l - m.r)).tickFormat(''));
  if (opt.ref != null) svg.append('line').attr('x1', m.l).attr('x2', W - m.r).attr('y1', y(opt.ref)).attr('y2', y(opt.ref)).attr('stroke', 'var(--line2)').attr('stroke-dasharray', '3 3');
  series.forEach((s) => {
    if (s.area) svg.append('path').datum(s.points).attr('fill', s.color).attr('fill-opacity', .08).attr('d', d3.area().x((p) => x(p.d)).y0(H - m.b).y1((p) => y(p.v)));
    svg.append('path').datum(s.points).attr('fill', 'none').attr('stroke', s.color).attr('stroke-width', s.width || 2).attr('stroke-linejoin', 'round').attr('d', d3.line().x((p) => x(p.d)).y((p) => y(p.v)));
  });
  svg.append('g').attr('class', 'ax').attr('transform', `translate(0,${H - m.b})`).call(d3.axisBottom(x).ticks(Math.max(2, Math.floor(W / 120))).tickSizeOuter(0)).call((g) => g.select('.domain').remove());
  svg.append('g').attr('class', 'ax').attr('transform', `translate(${m.l},0)`).call((yTicks ? d3.axisLeft(y).tickValues(yTicks) : d3.axisLeft(y).ticks(4)).tickFormat(opt.yTick || null)).call((g) => g.select('.domain').remove()).call((g) => g.selectAll('line').remove());
  const vl = svg.append('line').attr('y1', m.t).attr('y2', H - m.b).attr('stroke', 'var(--muted)').attr('stroke-width', 1).attr('opacity', 0);
  const dots = series.map((s) => svg.append('circle').attr('r', 4).attr('fill', s.color).attr('stroke', 'var(--panel)').attr('stroke-width', 2).attr('opacity', 0));
  const base = series[0].points, bis = d3.bisector((p) => p.d).center;
  svg.append('rect').attr('x', m.l).attr('y', m.t).attr('width', W - m.l - m.r).attr('height', H - m.t - m.b).attr('fill', 'transparent')
    .on('pointermove', function (e) {
      const [mx] = d3.pointer(e, this); const d = x.invert(mx);
      vl.attr('x1', x(base[bis(base, d)].d)).attr('x2', x(base[bis(base, d)].d)).attr('opacity', .4);
      const lines = series.map((s, i) => { const p = s.points[bis(s.points, d)]; dots[i].attr('cx', x(p.d)).attr('cy', y(p.v)).attr('opacity', 1); return `<div class="r"><span><i style="display:inline-block;width:8px;height:8px;border-radius:2px;background:${s.color};margin-right:6px"></i>${esc(s.name)}</span><b class="num">${(opt.fmt || ((v) => n(v)))(p.v)}</b></div>`; });
      tip.show(`<div class="dim tiny" style="margin-bottom:4px">${fdate(base[bis(base, d)].d.toISOString().slice(0, 10))}</div>${lines.join('')}`, e);
    })
    .on('pointerleave', () => { tip.hide(); vl.attr('opacity', 0); dots.forEach((c) => c.attr('opacity', 0)); });
  el.replaceChildren(svg.node());
}

function fanChart(el, mc) {
  const ab = mc.abanico, N = ab.p50.length;
  const rows = [{ s: 0, p5: 100, p25: 100, p50: 100, p75: 100, p95: 100 }].concat(d3.range(N).map((i) => ({ s: i + 1, p5: 100 * ab.p5[i], p25: 100 * ab.p25[i], p50: 100 * ab.p50[i], p75: 100 * ab.p75[i], p95: 100 * ab.p95[i] })));
  const W = el.clientWidth || 600, H = 260, m = { t: 12, r: 52, b: 26, l: 40 };
  const x = d3.scaleLinear().domain([0, N]).range([m.l, W - m.r]);
  const y = d3.scaleLinear().domain([Math.min(60, d3.min(rows, (r) => r.p5)) - 2, d3.max(rows, (r) => r.p95) + 4]).range([H - m.b, m.t]).nice();
  const svg = d3.create('svg').attr('viewBox', `0 0 ${W} ${H}`).attr('height', H).attr('role', 'img').attr('aria-label', 'Escenarios de valor de USD 100 a 52 semanas');
  svg.append('g').attr('class', 'grid').attr('transform', `translate(${m.l},0)`).call(d3.axisLeft(y).ticks(5).tickSize(-(W - m.l - m.r)).tickFormat(''));
  svg.append('path').datum(rows).attr('fill', '#60a5fa').attr('fill-opacity', .12).attr('d', d3.area().x((r) => x(r.s)).y0((r) => y(r.p5)).y1((r) => y(r.p95)));
  svg.append('path').datum(rows).attr('fill', '#60a5fa').attr('fill-opacity', .22).attr('d', d3.area().x((r) => x(r.s)).y0((r) => y(r.p25)).y1((r) => y(r.p75)));
  svg.append('path').datum(rows).attr('fill', 'none').attr('stroke', '#60a5fa').attr('stroke-width', 2.2).attr('d', d3.line().x((r) => x(r.s)).y((r) => y(r.p50)));
  svg.append('line').attr('x1', m.l).attr('x2', W - m.r).attr('y1', y(65)).attr('y2', y(65)).attr('stroke', '#f87171').attr('stroke-dasharray', '5 4');
  svg.append('text').attr('x', m.l + 6).attr('y', y(65) - 6).style('fill', '#f87171').text('Tu límite: −35%');
  svg.append('line').attr('x1', m.l).attr('x2', W - m.r).attr('y1', y(100)).attr('y2', y(100)).attr('stroke', 'var(--line2)');
  const last = rows.at(-1);
  [['p95', 'Optimista'], ['p50', 'Central'], ['p5', 'Pesimista']].forEach(([k, lab]) => svg.append('text').attr('x', W - m.r + 6).attr('y', y(last[k]) + 4).style('fill', 'var(--muted)').text(Math.round(last[k])));
  svg.append('g').attr('class', 'ax').attr('transform', `translate(0,${H - m.b})`).call(d3.axisBottom(x).ticks(6).tickFormat((d) => d === 0 ? 'hoy' : `${d}s`)).call((g) => g.select('.domain').remove());
  svg.append('g').attr('class', 'ax').attr('transform', `translate(${m.l},0)`).call(d3.axisLeft(y).ticks(5)).call((g) => g.select('.domain').remove()).call((g) => g.selectAll('line').remove());
  const bis = d3.bisector((r) => r.s).center;
  svg.append('rect').attr('x', m.l).attr('y', m.t).attr('width', W - m.l - m.r).attr('height', H - m.t - m.b).attr('fill', 'transparent')
    .on('pointermove', function (e) { const r = rows[bis(rows, x.invert(d3.pointer(e, this)[0]))]; tip.show(`<div class="dim tiny">Semana ${r.s}</div><div class="r"><span>Optimista (p95)</span><b class="num">${n(r.p95, 0)}</b></div><div class="r"><span>Central</span><b class="num">${n(r.p50, 0)}</b></div><div class="r"><span>Pesimista (p5)</span><b class="num">${n(r.p5, 0)}</b></div>`, e); })
    .on('pointerleave', tip.hide);
  el.replaceChildren(svg.node());
}

function stackedRegimes(el, hist, states, price, h = 220) {
  const rows = hist.fechas.map((f, i) => { const o = { d: new Date(f + 'T12:00:00') }; states.forEach((_, k) => { o['p' + k] = hist.probs[i][k]; }); return o; });
  const W = el.clientWidth || 600, H = h, m = { t: 8, r: 48, b: 24, l: 8 };
  const x = d3.scaleUtc().domain(d3.extent(rows, (r) => r.d)).range([m.l, W - m.r]);
  const y = d3.scaleLinear().domain([0, 1]).range([H - m.b, m.t]);
  const keys = states.map((_, k) => 'p' + k);
  const svg = d3.create('svg').attr('viewBox', `0 0 ${W} ${H}`).attr('height', H).attr('role', 'img').attr('aria-label', 'Historia de regímenes');
  svg.append('g').selectAll('path').data(d3.stack().keys(keys)(rows)).join('path').attr('fill', (d, i) => regimeStyle(states[i]).c).attr('fill-opacity', .4)
    .attr('d', d3.area().x((p) => x(p.data.d)).y0((p) => y(p[0])).y1((p) => y(p[1])).curve(d3.curveStepAfter));
  if (price) {
    const pp = price.fechas.map((f, i) => ({ d: new Date(f + 'T12:00:00'), v: price.valores[i] })).filter((p) => p.d >= rows[0].d);
    const yp = d3.scaleLog().domain(d3.extent(pp, (p) => p.v)).range([H - m.b - 4, m.t + 4]);
    svg.append('path').datum(pp).attr('fill', 'none').attr('stroke', 'var(--fg)').attr('stroke-width', 1.6).attr('d', d3.line().x((p) => x(p.d)).y((p) => yp(p.v)));
    const tks = yp.ticks(4).filter((t, i, a) => a.length < 6 || i % 2 === 0);
    svg.append('g').attr('class', 'ax').attr('transform', `translate(${W - m.r},0)`).call(d3.axisRight(yp).tickValues(tks).tickFormat(d3.format('~s'))).call((g) => g.select('.domain').remove());
  }
  svg.append('g').attr('class', 'ax').attr('transform', `translate(0,${H - m.b})`).call(d3.axisBottom(x).ticks(Math.max(2, Math.floor(W / 120))).tickSizeOuter(0)).call((g) => g.select('.domain').remove());
  const bis = d3.bisector((r) => r.d).center;
  svg.append('rect').attr('x', m.l).attr('y', m.t).attr('width', W - m.l - m.r).attr('height', H - m.t - m.b).attr('fill', 'transparent')
    .on('pointermove', function (e) { const r = rows[bis(rows, x.invert(d3.pointer(e, this)[0]))]; tip.show(`<div class="dim tiny">${fdate(r.d.toISOString().slice(0, 10))}</div>` + states.map((s, k) => `<div class="r"><span><i class="rdot" style="background:${regimeStyle(s).c};margin-right:6px"></i>${esc(s)}</span><b class="num">${pct(r['p' + k], 0)}</b></div>`).join(''), e); })
    .on('pointerleave', tip.hide);
  el.replaceChildren(svg.node());
}

function heatmap(el, labels, M, opt = {}) {
  const k = labels.length, W = el.clientWidth || 400;
  const lw = Math.min(150, Math.max(90, W * .28)), cell = Math.min(64, (W - lw - 6) / k), H = 34 + cell * k;
  const svg = d3.create('svg').attr('viewBox', `0 0 ${W} ${H}`).attr('height', H).attr('role', 'img').attr('aria-label', opt.label || 'Matriz');
  labels.forEach((s, j) => {
    svg.append('text').attr('x', lw + j * cell + cell / 2).attr('y', 22).attr('text-anchor', 'middle').text(opt.short ? opt.short(s) : s.slice(0, 6));
    svg.append('text').attr('x', lw - 8).attr('y', 34 + j * cell + cell / 2 + 4).attr('text-anchor', 'end').style('fill', opt.cur === j ? 'var(--fg)' : 'var(--dim)').style('font-weight', opt.cur === j ? 600 : 400).text(s);
  });
  M.forEach((row, i) => row.forEach((v, j) => {
    const g = svg.append('g');
    g.append('rect').attr('x', lw + j * cell + 2).attr('y', 34 + i * cell + 2).attr('width', cell - 4).attr('height', cell - 4).attr('rx', 6).attr('fill', '#60a5fa').attr('fill-opacity', .06 + .85 * v).attr('stroke', opt.cur === i ? 'var(--fg)' : 'none').attr('stroke-opacity', .5);
    g.append('text').attr('x', lw + j * cell + cell / 2).attr('y', 34 + i * cell + cell / 2 + 4).attr('text-anchor', 'middle').style('fill', v > .55 ? '#0b0f14' : 'var(--fg)').style('font-weight', 500).text(Math.round(v * 100));
    g.on('pointermove', (e) => tip.show(`<b>${esc(labels[i])}</b> → <b>${esc(labels[j])}</b><div class="num">${pct(v)}${opt.counts ? ` · ${opt.counts[i][j]} casos` : ''}</div>`, e)).on('pointerleave', tip.hide);
  }));
  el.replaceChildren(svg.node());
}

// ------------------------------------------------------------------ vistas
const VIEWS = {};
const ICON = {
  scale: '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3v18M5 7h14M5 7l-3 6a3 3 0 0 0 6 0zM19 7l-3 6a3 3 0 0 0 6 0z"/></svg>',
  wave: '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M2 12c2-4 4-4 6 0s4 4 6 0 4-4 6 0"/></svg>',
  flask: '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M9 3h6M10 3v6L4 19a1 1 0 0 0 1 2h14a1 1 0 0 0 1-2l-6-10V3"/></svg>',
};

VIEWS.inicio = () => {
  const pf = portfolio(), dec = decision();
  const rm = S.data.regimen_mercado?.resumen, rb = S.data.regimen_btc?.resumen, c = S.data.cartera;
  const rsM = regimeStyle(rm?.regimen_actual), rsB = regimeStyle(rb?.regimen_actual);
  const p35 = c?.montecarlo?.prob_caida_mayor_35;
  const riskLevel = p35 == null ? null : p35 > .10 ? { t: 'Alto', c: 'down' } : p35 > .05 ? { t: 'Moderado', c: 'amber' } : { t: 'Bajo', c: 'up' };
  const hasPf = !!pf;
  const cur = rm ? rm.estados.indexOf(rm.regimen_actual) : -1;
  return `
  <div class="grid g-hero">
    <div class="card">
      <div class="label"><span>Tu cartera</span><span class="more">${hasPf ? (pf.allLive ? 'precios en vivo' : 'precio de cierre') : ''}</span></div>
      ${hasPf ? `
        <div class="big num">${usd(pf.total)}</div>
        <div class="row">
          <span class="pill ${pf.dayPnl >= 0 ? 'up' : 'down'} num">${spct(pf.dayChg, 2)} hoy</span>
          <span class="num ${cls(pf.dayPnl)}">${pf.dayPnl >= 0 ? '+' : '−'}${usd(Math.abs(pf.dayPnl))}</span>
          <span class="dim small" id="vs-spy"></span>
        </div>
        <div class="chart" id="pf-chart" style="margin-top:14px"></div>
        <div class="legend"><span><i style="background:var(--green)"></i>Tu mezcla actual</span><span><i style="background:var(--muted)"></i>Solo S&amp;P 500</span><span class="dim">último año, base 100</span></div>
      ` : `
        <div class="mid">Cargá tus tenencias</div>
        <p class="muted">Con la cantidad de CEDEARs y de BTC que tenés, la app calcula tu valor en dólares en vivo y te dice cuánto comprar o vender.</p>
        <button class="btn primary" data-act="setup">Cargar mis tenencias</button>`}
    </div>

    <div class="card decision click" data-go="decision">
      <div class="label"><span>Decisión de la semana</span><span class="more">ver por qué →</span></div>
      ${dec ? `
        <div class="verb ${dec.hold ? 'hold' : 'move'}">${dec.hold ? 'MANTENER' : 'REBALANCEAR'}</div>
        <div class="muted small">${dec.hold ? 'Ninguna señal justifica pagar comisiones esta semana.' : 'El régimen actual favorece un pequeño ajuste.'}</div>
        ${dec.hold ? '' : `<ul class="actions">${dec.moves.map((r) => `
          <li><span class="tag ${r.delta > 0 ? 'buy' : 'sell'}">${r.delta > 0 ? 'COMPRAR' : 'VENDER'}</span>
              <span><b>${esc(assetName(r.a))}</b><div class="dim tiny">${esc(ASSET[r.a]?.where || '')}</div></span>
              <span class="num" style="text-align:right">${r.usd != null ? usd(Math.abs(r.usd)) : spct(r.delta, 1)}<div class="dim tiny">${pct(r.actual, 0)} → ${pct(r.target, 0)}</div></span></li>`).join('')}</ul>
          <p class="note">Costo estimado: <span class="num">${dec.costUsd != null ? usd(dec.costUsd) : pct(dec.cost, 2)}</span> en comisiones.</p>`}
      ` : '<div class="empty">Sin datos del motor</div>'}
    </div>
  </div>

  <div class="grid g3" style="margin-top:var(--gap)">
    <div class="card click" data-go="riesgo">
      <div class="label"><span>Riesgo de caer más de 35% en 12 meses</span></div>
      <div class="row" style="align-items:baseline;gap:12px"><div class="mid num">${pct(p35, 1)}</div>${riskLevel ? `<span class="pill ${riskLevel.c === 'up' ? 'up' : riskLevel.c === 'amber' ? 'warn' : 'down'}">${riskLevel.t}</span>` : ''}</div>
      <div class="meter"><span class="lim" style="left:${10 / 25 * 100}%"></span><span class="mark" style="left:${Math.min(100, (p35 || 0) / .25 * 100)}%"></span></div>
      <div class="scale"><span>0%</span><span>alerta 10%</span><span>25%+</span></div>
      <p class="note">Caída actual desde el máximo: <span class="num ${cls(c?.rendimiento_5a?.caida_actual)}">${pct(c?.rendimiento_5a?.caida_actual)}</span></p>
    </div>
    <div class="card click" data-go="mercado">
      <div class="label"><span>Clima del mercado</span><span class="more">S&amp;P 500</span></div>
      <div class="row" style="margin-top:8px"><span class="rdot" style="background:${rsM.c};width:12px;height:12px"></span><span class="mid" style="margin:0">${esc(rsM.word)}</span></div>
      <div class="muted small" style="margin-top:4px">${esc(rm?.regimen_actual || '')} · seguir así en 1 mes: <span class="num">${rm ? pct(rm.pronostico['4s'][cur], 0) : '—'}</span></div>
      <div class="strip" id="strip-mkt"></div>
      <div class="scale" style="margin-top:4px"><span>hace 2 años</span><span>hoy</span></div>
    </div>
    <div class="card click" data-go="mercado">
      <div class="label"><span>Clima de Bitcoin</span><span class="more num" id="btc-live"></span></div>
      <div class="row" style="margin-top:8px"><span class="rdot" style="background:${rsB.c};width:12px;height:12px"></span><span class="mid" style="margin:0">${esc(rsB.word)}</span></div>
      <div class="muted small" style="margin-top:4px">${esc(rb?.regimen_actual || '')} · volatilidad esperada en 3 meses: <span class="num">${pct(c?.garch?.BTC?.vol_pronostico_63d_anual, 0)}</span></div>
      <div class="strip" id="strip-btc"></div>
      <div class="scale" style="margin-top:4px"><span>hace 2 años</span><span>hoy</span></div>
    </div>
  </div>

  <div class="grid g2" style="margin-top:var(--gap)">
    <div class="card">
      <div class="label"><span>Composición: hoy vs. propuesta</span></div>
      <div class="alloc" id="alloc"></div>
      <div class="legend" id="alloc-legend"></div>
    </div>
    <div class="card">
      <div class="label"><span>Lo que tenés que saber</span></div>
      <div class="why" style="margin-top:12px" id="insights"></div>
    </div>
  </div>`;
};

VIEWS.inicio.after = () => {
  const pf = portfolio(), c = S.data.cartera;
  // gráfico: mezcla actual vs SPY, último año
  const el = $('#pf-chart');
  if (el && pf) {
    const spy = S.data.regimen_mercado?.spy_historia, btc = S.data.regimen_btc?.btc_historia;
    if (spy) {
      const N = 53, sp = spy.fechas.slice(-N).map((f, i, a) => ({ f, v: spy.valores.slice(-N)[i] }));
      const bmap = btc ? new Map(btc.fechas.map((f, i) => [f, btc.valores[i]])) : new Map();
      const wB = pf.rows.filter((r) => r.sym === 'BTC').reduce((s, r) => s + r.w, 0);
      const wOther = 1 - wB;
      let b0 = null;
      const mix = [], ref = [];
      sp.forEach((p, i) => {
        const bv = bmap.get(p.f);
        if (b0 == null && bv) b0 = bv;
        const d = new Date(p.f + 'T12:00:00');
        ref.push({ d, v: 100 * p.v / sp[0].v });
        mix.push({ d, v: 100 * (wOther * p.v / sp[0].v + (b0 && bv ? wB * bv / b0 : wB)) });
      });
      lineChart(el, [{ name: 'Tu mezcla', color: 'var(--green)', points: mix, area: true, width: 2.2 }, { name: 'S&P 500', color: 'var(--muted)', points: ref, width: 1.4 }], { h: 170, ref: 100, fmt: (v) => n(v, 1), label: 'Tu mezcla actual contra el S&P 500 en el último año' });
      const dm = mix.at(-1).v - 100, dr = ref.at(-1).v - 100;
      const vs = $('#vs-spy'); if (vs) vs.innerHTML = `Último año: <span class="num ${cls(dm)}">${spct(dm / 100)}</span> vs S&amp;P <span class="num ${cls(dr)}">${spct(dr / 100)}</span>`;
    }
  }
  // franjas de régimen (2 años)
  [['strip-mkt', S.data.regimen_mercado], ['strip-btc', S.data.regimen_btc]].forEach(([id, d]) => {
    const s = $('#' + id); if (!s || !d) return;
    const h = d.historia, st = d.resumen.estados, last = h.probs.slice(-104);
    s.innerHTML = last.map((p) => `<i style="background:${regimeStyle(st[p.indexOf(Math.max(...p))]).c};opacity:.85"></i>`).join('');
  });
  const bl = $('#btc-live'); const bp = priceOf('BTC'); if (bl && bp) bl.innerHTML = `${usd(bp.px)} <span class="${cls(bp.chg)}">${bp.chg != null ? spct(bp.chg) : ''}</span>`;
  // composición
  const dec = decision(), al = $('#alloc');
  if (al && dec) {
    const bar = (label, key) => { const parts = dec.rows.filter((r) => r[key] > .004); return `<div><div class="small muted" style="margin-bottom:6px">${label}</div><div class="bar">${parts.map((r) => `<span style="width:${r[key] * 100}%;background:${assetColor(r.a)}" title="${esc(assetName(r.a))} ${pct(r[key], 1)}">${r[key] > (innerWidth < 760 ? .16 : .1) ? esc(r.a) + ' ' + pct(r[key], 0) : ''}</span>`).join('')}</div></div>`; };
    al.innerHTML = bar('Hoy', 'actual') + bar('Propuesta', 'target');
    const used = dec.rows.filter((r) => r.actual > .004 || r.target > .004);
    $('#alloc-legend').innerHTML = used.map((r) => `<span><i style="background:${assetColor(r.a)}"></i>${esc(assetName(r.a))}</span>`).join('');
    const cc = S.data.cartera;
    if (cc) $('#alloc-legend').insertAdjacentHTML('afterend', `<dl class="kv" style="margin-top:18px;padding-top:14px;border-top:1px solid var(--line)"><dt>Volatilidad anual hoy</dt><dd class="num">${pct(cc.vol_anual_cartera, 1)}</dd><dt>Volatilidad con la propuesta</dt><dd class="num">${pct(cc.propuesta.vol_esperada_anual, 1)}</dd><dt>Retorno esperado con la propuesta</dt><dd class="num">${spct(cc.propuesta.retorno_esperado_anual, 1)} anual</dd></dl><p class="note">El retorno esperado es una estimación del modelo con mucho margen de error; sirve para comparar opciones, no como promesa.</p>`);
  }
  // insights en castellano
  const ins = $('#insights');
  if (ins && c) {
    const items = [];
    const rc = c.contribucion_riesgo || {};
    if (rc.BTC != null && c.pesos?.BTC) items.push({ ico: ICON.scale, c: '#f7931a', h: `Bitcoin pesa ${pct(c.pesos.BTC, 0)} de tu plata, pero ${pct(rc.BTC, 0)} de tu riesgo`, p: 'Es normal por su volatilidad, pero es la palanca principal si querés bajar el riesgo.' });
    const rm = S.data.regimen_mercado?.resumen;
    if (rm) items.push({ ico: ICON.wave, c: regimeStyle(rm.regimen_actual).c, h: `Mercado ${regimeStyle(rm.regimen_actual).word.toLowerCase()} hace ${rm.semanas_en_regimen} semanas`, p: regimeText(rm.regimen_actual) });
    const bt = S.data.backtest?.estrategias;
    if (bt && bt['Regímenes de Markov'] && bt['Buy & hold SPY']) { const a = bt['Regímenes de Markov'], b = bt['Buy & hold SPY']; items.push({ ico: ICON.flask, c: '#94a3b8', h: `El modelo, hasta ahora, empata con el S&P 500`, p: `En 14 años rindió ${pct(a.cagr)} anual contra ${pct(b.cagr)}. Su valor hoy es medir el riesgo, no prometer ganarle al índice.` }); }
    ins.innerHTML = items.slice(0, 3).map((i) => `<div class="item"><div class="ico" style="background:${i.c}22;color:${i.c}">${i.ico}</div><div><h3>${esc(i.h)}</h3><p>${esc(i.p)}</p></div></div>`).join('');
  }
};

VIEWS.decision = () => {
  const dec = decision(); if (!dec) return '<div class="empty">Sin datos</div>';
  const rm = S.data.regimen_mercado?.resumen, v = S.data.regimen_mercado?.variables_hoy || {};
  const p1 = dec.p.probabilidades_regimen_proxima_semana || {};
  const ord = dec.rows.slice().sort((a, b) => b.target + b.actual - a.target - a.actual);
  return `
  <div class="grid g2">
    <div class="card decision">
      <div class="label"><span>Esta semana</span></div>
      <div class="verb ${dec.hold ? 'hold' : 'move'}">${dec.hold ? 'MANTENER' : 'REBALANCEAR'}</div>
      ${dec.hold ? '<p class="muted">Ningún peso se aleja más de 5 puntos de su objetivo, así que operar costaría más de lo que aporta.</p>' : `
      <ul class="actions">${dec.moves.map((r) => `<li><span class="tag ${r.delta > 0 ? 'buy' : 'sell'}">${r.delta > 0 ? 'COMPRAR' : 'VENDER'}</span><span><b>${esc(assetName(r.a))}</b><div class="dim tiny">${esc(ASSET[r.a]?.where || '')}</div></span><span class="num" style="text-align:right">${r.usd != null ? usd(Math.abs(r.usd)) : ''}<div class="dim tiny">${pct(r.actual, 0)} → ${pct(r.target, 0)}</div></span></li>`).join('')}</ul>
      <p class="note">Comisiones estimadas: <span class="num">${dec.costUsd != null ? usd(dec.costUsd) : pct(dec.cost, 2)}</span>. Riesgo esperado después del cambio: volatilidad de <span class="num">${pct(dec.p.vol_esperada_anual, 0)}</span> anual (máximo permitido <span class="num">${pct(dec.p.vol_maxima_permitida, 0)}</span>).</p>`}
    </div>
    <div class="card">
      <div class="label"><span>Por qué: el contexto</span></div>
      <div class="row" style="margin:10px 0 6px"><span class="rdot" style="background:${regimeStyle(rm?.regimen_actual).c};width:12px;height:12px"></span><b>${esc(rm?.regimen_actual)}</b><span class="dim small">confianza del modelo ${pct(rm?.confianza, 0)}</span></div>
      <p class="muted small" style="margin:0 0 12px">${esc(regimeText(rm?.regimen_actual))}</p>
      <dl class="kv">
        <dt>S&amp;P 500, último mes</dt><dd class="num ${cls(v.ret_4s)}">${spct(Math.exp(v.ret_4s || 0) - 1)}</dd>
        <dt>Volatilidad del último mes</dt><dd class="num">${pct(Math.exp(v.vol_4s ?? NaN), 0)} anual</dd>
        <dt>VIX (índice del miedo)</dt><dd class="num">${n(Math.exp(v.vix_log ?? NaN), 1)}</dd>
        <dt>Curva de tasas 10 años − 3 meses</dt><dd class="num">${n(v.curva, 2)} pp</dd>
      </dl>
      <p class="note">Próxima semana: ${Object.entries(p1).map(([k, x]) => `${esc(k)} <span class="num">${pct(x, 0)}</span>`).join(' · ')}</p>
    </div>
  </div>
  <div class="sec">
    <h2>Activo por activo</h2>
    <p class="lead">El modelo parte de tu cartera actual y solo la mueve cuando la historia de regímenes como el de hoy aporta evidencia. Las barras verdes indican qué tan sólida es esa evidencia.</p>
    <div class="why">${ord.filter((r) => r.actual > .001 || r.target > .001 || (Math.abs(r.t) >= 1.5 && !['cash', 'na'].includes(ASSET[r.a]?.kind))).map((r) => {
      const e = evidence(r.t);
      const verdict = Math.abs(r.delta) < MIN_TRADE_PP ? 'se mantiene' : r.delta > 0 ? `sube a ${pct(r.target, 0)}` : `baja a ${pct(r.target, 0)}`;
      const na = ASSET[r.a]?.kind === 'na';
      return `<div class="item"><div class="ico" style="background:${assetColor(r.a)}22;color:${assetColor(r.a)}">${esc(r.a)}</div><div>
        <h3>${esc(assetName(r.a))}: ${verdict} ${evBars(r.t)}</h3>
        <p>En regímenes como el actual rindió <b class="num ${cls(r.opinion)}">${spct(r.opinion)}</b> anual. Evidencia ${e.k}${e.k === 'débil' ? ', así que casi no influye' : ''}. ${na ? 'No cotiza en Bull Market: se usa solo como referencia.' : ''}</p></div></div>`;
    }).join('')}</div>
    <details class="more"><summary>Detalle técnico</summary>
      <div class="tw" style="margin-top:10px"><table class="t"><thead><tr><th>Activo</th><th>Hoy</th><th>Objetivo</th><th>Retorno en el régimen</th><th>Estadístico t</th><th>Confianza</th><th>Retorno combinado</th></tr></thead><tbody>
      ${dec.rows.map((r) => `<tr><td>${esc(r.a)}</td><td class="num">${pct(r.actual)}</td><td class="num">${pct(r.target)}</td><td class="num">${spct(r.opinion)}</td><td class="num">${n(r.t, 2)}</td><td class="num">${pct(r.conf, 0)}</td><td class="num">${spct(r.post)}</td></tr>`).join('')}
      </tbody></table></div>
      <p class="note">${esc(dec.p.metodo || '')} Muestra efectiva: ${n(dec.p.muestra_efectiva_semanas, 0)} semanas.</p>
    </details>
  </div>`;
};

VIEWS.riesgo = () => {
  const c = S.data.cartera; if (!c) return '<div class="empty">Sin datos</div>';
  const mc = c.montecarlo, pf = portfolio(), tot = pf ? pf.total : null;
  const money = (r) => tot != null ? `<div class="dim tiny num">${r >= 0 ? '+' : '−'}${usd(Math.abs(r * tot))}</div>` : '';
  const rc = c.contribucion_riesgo || {};
  return `
  <div class="grid g3">
    <div class="card"><div class="label">En 12 meses, escenario central</div><div class="mid num ${cls(mc.retorno_percentiles.p50)}">${spct(mc.retorno_percentiles.p50)}</div>${money(mc.retorno_percentiles.p50)}<p class="note">9 de cada 10 escenarios terminan entre <span class="num">${spct(mc.retorno_percentiles.p5)}</span> y <span class="num">${spct(mc.retorno_percentiles.p95)}</span>.</p></div>
    <div class="card"><div class="label">Probabilidad de terminar el año perdiendo</div><div class="mid num">${pct(mc.prob_perdida, 0)}</div><p class="note">Caída máxima típica dentro del año: <span class="num">${pct(mc.max_caida_percentiles.p50, 0)}</span>; en un año malo (1 de cada 20): <span class="num">${pct(mc.max_caida_percentiles.p5, 0)}</span>.</p></div>
    <div class="card"><div class="label">Una semana mala (1 de cada 20)</div><div class="mid num down">−${pct(c.var_cvar_semanal.var_historico, 1)}</div>${tot != null ? `<div class="dim tiny num">−${usd(c.var_cvar_semanal.var_historico * tot)}</div>` : ''}<p class="note">Si cae peor que eso, en promedio se pierde <span class="num">${pct(c.var_cvar_semanal.cvar_historico, 1)}</span>.</p></div>
  </div>
  <div class="card" style="margin-top:var(--gap)">
    <div class="label"><span>Qué puede pasar con US$ 100 en el próximo año</span><span class="more">${n(mc.simulaciones, 0)} escenarios</span></div>
    <div class="chart" id="fan" style="margin-top:10px"></div>
    <p class="note">Banda clara: 90% de los escenarios. Banda oscura: la mitad central. Cada escenario encadena regímenes según su probabilidad de transición y usa semanas reales de la historia, con sus caídas bruscas incluidas.</p>
  </div>
  <div class="grid g2" style="margin-top:var(--gap)">
    <div class="card">
      <div class="label">Si se repitiera una crisis</div>
      <div class="tw" style="margin-top:8px"><table class="t"><thead><tr><th>Episodio</th><th>Tu cartera</th>${tot != null ? '<th>En dólares</th>' : ''}</tr></thead><tbody>
      ${c.estres.map((s) => `<tr><td>${esc(s.escenario)}${s.sin_datos.length ? `<div class="dim tiny">sin datos de ${esc(s.sin_datos.join(', '))}</div>` : ''}</td><td class="num ${cls(s.cartera)}">${spct(s.cartera)}</td>${tot != null ? `<td class="num ${cls(s.cartera)}">${s.cartera != null ? (s.cartera < 0 ? '−' : '+') + usd(Math.abs(s.cartera * tot)) : '—'}</td>` : ''}</tr>`).join('')}
      </tbody></table></div>
    </div>
    <div class="card">
      <div class="label">De dónde viene el riesgo</div>
      <div class="alloc">${Object.keys(rc).map((a) => `<div><div class="row small" style="justify-content:space-between"><b>${esc(assetName(a))}</b><span class="muted">plata <span class="num">${pct(c.pesos[a], 0)}</span> · riesgo <span class="num">${pct(rc[a], 0)}</span></span></div>
        <div class="bar" style="height:10px;margin-top:6px"><span style="width:${c.pesos[a] * 100}%;background:var(--line2)"></span></div>
        <div class="bar" style="height:10px;margin-top:4px"><span style="width:${rc[a] * 100}%;background:${assetColor(a)}"></span></div></div>`).join('')}</div>
      <p class="note">Barra gris: cuánto de tu plata. Barra de color: cuánto del riesgo total aporta. Volatilidad esperada de BTC en 3 meses: <span class="num">${pct(c.garch?.BTC?.vol_pronostico_63d_anual, 0)}</span> anual; del S&amp;P 500: <span class="num">${pct(c.garch?.SPY?.vol_pronostico_63d_anual, 0)}</span>.</p>
    </div>
  </div>`;
};
VIEWS.riesgo.after = () => { const el = $('#fan'); if (el && S.data.cartera) fanChart(el, S.data.cartera.montecarlo); };

VIEWS.oportunidades = () => {
  const u = S.data.universo; if (!u) return '<div class="empty">Sin datos</div>';
  const o = S.ui.op || (S.ui.op = { sort: 'momentum', q: '' });
  return `
  <p class="lead">${n(u.cedears_liquidos, 0)} CEDEARs con liquidez suficiente en BYMA (de ${n(u.cedears_total, 0)} listados) y ${u.cripto.length} criptomonedas con más de US$ 50 M de volumen diario. Es un punto de partida para investigar, no una recomendación de compra.</p>
  <div class="row" style="justify-content:space-between;margin-bottom:12px">
    <div class="chips" style="margin:0">
      ${[['momentum', 'Tendencia más fuerte'], ['ccl', 'Más baratos en pesos'], ['caida', 'Más castigados'], ['estable', 'Menos volátiles']].map(([k, l]) => `<button class="chip ${o.sort === k ? 'on' : ''}" data-sort="${k}">${l}</button>`).join('')}
    </div>
    <input class="in" id="q" placeholder="Buscar ticker…" value="${esc(o.q)}" style="width:180px">
  </div>
  <div class="card tw" style="padding:6px 10px"><table class="t" id="ced"><thead><tr><th>CEDEAR</th><th>Precio (US$ MEP)</th><th>1 mes</th><th>12 meses</th><th>Tendencia</th><th>Volatilidad</th><th>Desde su máximo</th><th>Precio en pesos vs. resto</th></tr></thead><tbody></tbody></table></div>
  <p class="note">Tendencia: retorno de 12 meses sin el último mes, dividido por la volatilidad (más alto, más firme). "Precio en pesos vs. resto": compara el dólar implícito de ese CEDEAR con la mediana; negativo significa que está relativamente más barato.</p>
  <div class="sec"><h2>Criptomonedas en Binance</h2>
  <div class="card tw" style="padding:6px 10px"><table class="t"><thead><tr><th>Activo</th><th>Precio</th><th>24 h</th><th>Volumen 24 h</th></tr></thead><tbody>
  ${u.cripto.filter((r) => !/USD|^.*B$/.test(r.base) || r.base === 'BNB').map((r) => { const l = S.live.crypto[r.base]; const px = l ? l.px : r.lastPrice, ch = l ? l.chg : r.priceChangePercent / 100; return `<tr><td><b>${esc(r.base)}</b></td><td class="num">${(px < 0.01 ? 'US$ ' + px.toPrecision(3).replace('.', ',') : usd(px, px < 1 ? 4 : px < 100 ? 2 : 0))}</td><td class="num ${cls(ch)}">${spct(ch)}</td><td class="num">US$ ${d3.format('.3~s')(r.quoteVolume).replace('G', 'B')}</td></tr>`; }).join('')}
  </tbody></table></div></div>`;
};
VIEWS.oportunidades.after = () => {
  const o = S.ui.op, u = S.data.universo;
  const draw = () => {
    let rows = u.cedears.filter((r) => r.mom_12_1 != null && !r.dato_sospechoso);
    if (o.q) rows = rows.filter((r) => r.byma.toLowerCase().includes(o.q.toLowerCase()));
    if (o.sort === 'momentum') rows = rows.filter((r) => r.ranking_momentum != null).sort((a, b) => a.ranking_momentum - b.ranking_momentum);
    if (o.sort === 'ccl') rows = rows.filter((r) => r.ccl_desvio_vs_mediana != null).sort((a, b) => a.ccl_desvio_vs_mediana - b.ccl_desvio_vs_mediana);
    if (o.sort === 'caida') rows = rows.sort((a, b) => a.dist_max_52s - b.dist_max_52s);
    if (o.sort === 'estable') rows = rows.sort((a, b) => a.vol_3m - b.vol_3m);
    const tb = $('#ced tbody');
    tb.innerHTML = rows.slice(0, 40).map((r) => { const l = S.live.cedears[r.byma]; const px = l ? l.px : r.c_USD_MEP; const tr = r.mom_12_1 / r.vol_3m;
      return `<tr><td><b>${esc(r.byma)}</b></td><td class="num">${n(px, 2)}</td><td class="num ${cls(r.ret_1m)}">${spct(r.ret_1m)}</td><td class="num ${cls(r.ret_12m)}">${spct(r.ret_12m, 0)}</td><td class="num ${cls(tr)}">${n(tr, 2)}</td><td class="num">${pct(r.vol_3m, 0)}</td><td class="num">${pct(r.dist_max_52s, 0)}</td><td class="num ${r.ccl_desvio_vs_mediana < 0 ? 'up' : ''}">${spct(r.ccl_desvio_vs_mediana)}</td></tr>`; }).join('') || '<tr><td colspan="8" class="empty">Sin resultados</td></tr>';
  };
  draw();
  document.querySelectorAll('[data-sort]').forEach((b) => b.onclick = () => { o.sort = b.dataset.sort; document.querySelectorAll('[data-sort]').forEach((x) => x.classList.toggle('on', x === b)); draw(); });
  $('#q').oninput = (e) => { o.q = e.target.value; draw(); };
};

VIEWS.mercado = () => {
  const m = S.data.macro, rm = S.data.regimen_mercado, rb = S.data.regimen_btc;
  const plain = { DGS10: 'Tasa del bono a 10 años', DGS2: 'Tasa del bono a 2 años', T10Y2Y: 'Curva 10 años − 2 años', T10Y3M: 'Curva 10 años − 3 meses', BAMLH0A0HYM2: 'Prima de riesgo de bonos basura', BAMLC0A0CM: 'Prima de riesgo corporativa', DFF: 'Tasa de la Fed', T10YIE: 'Inflación esperada (10 años)', DTWEXBGS: 'Fortaleza del dólar', VIXCLS: 'VIX (miedo del mercado)', NFCI: 'Condiciones financieras (más alto = más estrés)', ICSA: 'Pedidos de subsidio por desempleo', UNRATE: 'Desempleo', CPIAUCSL: 'Índice de precios' };
  return `
  <div class="grid g2">
    ${[['Mercado (S&P 500)', rm, 'mk'], ['Bitcoin', rb, 'bk']].map(([t, d, id]) => d ? `<div class="card">
      <div class="label"><span>${t}</span><span class="more">últimos años</span></div>
      <div class="row" style="margin:8px 0"><span class="rdot" style="background:${regimeStyle(d.resumen.regimen_actual).c};width:12px;height:12px"></span><b>${esc(d.resumen.regimen_actual)}</b><span class="dim small">hace ${d.resumen.semanas_en_regimen} semanas</span></div>
      <div class="chart" id="${id}"></div>
      <div class="legend">${d.resumen.estados.map((s) => `<span><i style="background:${regimeStyle(s).c}"></i>${esc(s)}</span>`).join('')}<span><i style="background:var(--fg);height:2px"></i>precio</span></div>
    </div>` : '').join('')}
  </div>
  <div class="sec"><h2>Termómetro macro de EE. UU.</h2>
  <div class="card tw" style="padding:6px 10px"><table class="t"><thead><tr><th>Indicador</th><th>Hoy</th><th>Hace 1 mes</th><th>Hace 1 año</th><th>Respecto de los últimos 10 años</th></tr></thead><tbody>
  ${(m?.series || []).filter((s) => s.serie !== 'CPIAUCSL').map((s) => { const f = (v) => Math.abs(v) >= 1000 ? n(v, 0) : n(v, 2); return `<tr><td>${esc(plain[s.serie] || s.nombre)}<div class="dim tiny">${fdate(s.fecha)}</div></td><td class="num">${f(s.valor)}</td><td class="num">${s.cambio_1m != null ? f(s.valor - s.cambio_1m) : '—'}</td><td class="num">${s.cambio_12m != null ? f(s.valor - s.cambio_12m) : '—'}</td>
    <td><div class="row" style="justify-content:flex-end;gap:8px"><span class="tiny dim">bajo</span><span style="position:relative;width:110px;height:6px;border-radius:3px;background:var(--line2)"><span style="position:absolute;left:calc(${s.percentil_10a * 100}% - 5px);top:-3px;width:10px;height:12px;border-radius:3px;background:${s.percentil_10a > .9 || s.percentil_10a < .1 ? 'var(--amber)' : 'var(--fg)'}"></span></span><span class="tiny dim">alto</span></div></td></tr>`; }).join('')}
  </tbody></table></div>
  <p class="note">Inflación anual de EE. UU.: <span class="num">${pct(m?.inflacion_interanual_eeuu)}</span>. El marcador muestra dónde está cada indicador frente a sus valores de los últimos 10 años; en ámbar, los extremos.</p></div>`;
};
VIEWS.mercado.after = () => {
  const rm = S.data.regimen_mercado, rb = S.data.regimen_btc;
  if (rm && $('#mk')) stackedRegimes($('#mk'), rm.historia, rm.resumen.estados, rm.spy_historia);
  if (rb && $('#bk')) stackedRegimes($('#bk'), rb.historia, rb.resumen.estados, rb.btc_historia);
};

VIEWS.laboratorio = () => {
  const rm = S.data.regimen_mercado, rb = S.data.regimen_btc, bt = S.data.backtest;
  const lab = S.ui.lab || (S.ui.lab = { m: 'Mercado' });
  const d = lab.m === 'BTC' ? rb : rm;
  const emp = lab.m === 'BTC' ? d?.markov_empirico_btc : d?.markov_empirico_spy;
  const names = bt ? Object.keys(bt.estrategias) : [];
  return `
  <p class="lead">Las piezas del motor, para auditar cómo llega a cada conclusión.</p>
  <div class="chips">${['Mercado', 'BTC'].map((k) => `<button class="chip ${lab.m === k ? 'on' : ''}" data-lab="${k}">${k === 'BTC' ? 'Bitcoin' : 'Mercado'}</button>`).join('')}</div>
  <div class="grid g2">
    <div class="card"><div class="label">Probabilidad de pasar de un régimen a otro en una semana</div><div class="chart" id="hm-t" style="margin-top:10px"></div>
      <p class="note">Fila: régimen de esta semana; columna: el de la próxima (en %). La diagonal alta significa que los regímenes son persistentes: duran meses, no días.</p></div>
    <div class="card"><div class="label">Pronóstico del régimen</div>
      <div class="tw"><table class="t" style="margin-top:6px"><thead><tr><th>Régimen</th><th>Hoy</th><th>1 sem.</th><th>1 mes</th><th>3 meses</th><th>Dura en promedio</th></tr></thead><tbody>
      ${d ? d.resumen.estados.map((s, i) => `<tr><td><span class="rdot" style="background:${regimeStyle(s).c};margin-right:8px"></span>${esc(s)}</td><td class="num">${pct(d.resumen.probabilidades_hoy[i], 1)}</td><td class="num">${pct(d.resumen.pronostico['1s'][i], 0)}</td><td class="num">${pct(d.resumen.pronostico['4s'][i], 0)}</td><td class="num">${pct(d.resumen.pronostico['13s'][i], 0)}</td><td class="num">${n(d.resumen.duracion_esperada_semanas[i], 0)} sem.</td></tr>`).join('') : ''}
      </tbody></table></div>
      <p class="note">Modelo oculto de Markov con ${d?.resumen.estados.length} regímenes elegidos por criterio BIC. Variables: ${esc((d?.resumen.variables || []).join(', '))}. Usa solo información disponible hasta cada fecha.</p></div>
  </div>
  ${emp ? `<div class="card" style="margin-top:var(--gap)"><div class="label">¿La semana pasada predice la próxima?</div>
    <p class="muted small" style="margin:6px 0 10px">Casi no: después de cualquier tipo de semana, la siguiente se reparte en proporciones parecidas (cerca de 20% cada una). Por eso el modelo no usa el retorno de una semana sola, sino la combinación de volatilidad, crédito y curva.</p>
    <div class="chart" id="hm-e"></div></div>` : ''}
  ${bt ? `<div class="sec"><h2>Backtest ${fdate(bt.fechas[0])} – ${fdate(bt.fechas.at(-1))}</h2>
    <div class="card"><div class="chart" id="bt"></div><div class="legend">${names.map((k, i) => `<span><i style="background:${['#94a3b8', '#f7931a', '#60a5fa', '#a78bfa', '#34d399'][i % 5]}"></i>${esc(k)}</span>`).join('')}</div></div>
    <div class="card tw" style="margin-top:var(--gap);padding:6px 10px"><table class="t"><thead><tr><th>Estrategia</th><th>Rinde por año</th><th>Volatilidad</th><th>Peor caída</th><th>Retorno por unidad de riesgo</th><th>US$ 1 se volvió</th></tr></thead><tbody>
    ${names.map((k) => { const s = bt.estrategias[k]; return `<tr><td>${esc(k)}</td><td class="num">${pct(s.cagr)}</td><td class="num">${pct(s.vol)}</td><td class="num down">${pct(s.max_caida)}</td><td class="num">${n(s.sharpe, 2)}</td><td class="num">${usd(s.curva.at(-1), 2)}</td></tr>`; }).join('')}
    </tbody></table></div>
    <p class="note">Con comisiones y sin usar información futura: el modelo se reentrena cada 13 semanas solo con el pasado. La mezcla 85/15 incluye la suba histórica de Bitcoin desde 2014, que no debería esperarse que se repita.</p></div>` : ''}`;
};
VIEWS.laboratorio.after = () => {
  const lab = S.ui.lab, d = lab.m === 'BTC' ? S.data.regimen_btc : S.data.regimen_mercado;
  if (d && $('#hm-t')) heatmap($('#hm-t'), d.resumen.estados, d.resumen.matriz_transicion, { cur: d.resumen.estados.indexOf(d.resumen.regimen_actual), short: (s) => s.split(' ')[0].slice(0, 8) });
  const emp = lab.m === 'BTC' ? d?.markov_empirico_btc : d?.markov_empirico_spy;
  if (emp && $('#hm-e')) heatmap($('#hm-e'), emp.estados, emp.matriz_transicion, { cur: emp.estados.indexOf(emp.estado_actual), counts: emp.conteos, short: (s) => s.replace('Fuerte ', 'F. ') });
  const bt = S.data.backtest;
  if (bt && $('#bt')) {
    const dates = bt.fechas.map((f) => new Date(f + 'T12:00:00'));
    const cols = ['#94a3b8', '#f7931a', '#60a5fa', '#a78bfa', '#34d399'];
    lineChart($('#bt'), Object.entries(bt.estrategias).map(([k, s], i) => ({ name: k, color: cols[i % 5], width: k.startsWith('Reg') ? 2.4 : 1.4, points: s.curva.map((v, j) => ({ d: dates[j], v })) })), { log: true, h: 280, fmt: (v) => 'US$ ' + n(v, 2), yTick: d3.format('~g'), label: 'Valor de US$ 1 en cada estrategia' });
  }
  document.querySelectorAll('[data-lab]').forEach((b) => b.onclick = () => { S.ui.lab.m = b.dataset.lab; render(); });
};

VIEWS.ajustes = () => {
  const h = loadHoldings();
  return `
  <div class="grid g2">
    <div class="card"><div class="label">Tus tenencias</div>
      <p class="muted small">Se guardan solo en este navegador. No se suben a ningún lado.</p>
      <div class="tw"><table class="t"><thead><tr><th>Activo</th><th>Cantidad</th><th>Precio</th><th>Valor</th></tr></thead><tbody>
      ${(h?.items || []).map((it) => { const p = priceOf(it.sym); return `<tr><td><b>${esc(it.sym)}</b><div class="dim tiny">${it.kind === 'crypto' ? 'Binance' : 'CEDEAR · Bull Market'}</div></td><td class="num">${n(it.qty, it.kind === 'crypto' ? 6 : 0)}</td><td class="num">${p ? usd(p.px, 2) : '—'}</td><td class="num">${p ? usd(p.px * it.qty) : '—'}</td></tr>`; }).join('') || '<tr><td colspan="4" class="empty">Todavía no cargaste nada</td></tr>'}
      </tbody></table></div>
      <div class="row" style="margin-top:14px"><button class="btn primary" data-act="setup">Editar tenencias</button></div></div>
    <div class="card"><div class="label">Sobre los datos</div>
      <dl class="kv" style="margin-top:10px">
        <dt>Último análisis del motor</dt><dd>${fdate(S.data.meta?.generado)}</dd>
        <dt>Último dato de mercado</dt><dd>${fdate(S.data.meta?.ultimo_dato_mercado)}</dd>
        <dt>Precios en vivo</dt><dd>${S.live.ok ? 'conectado' : 'no disponibles'}</dd>
      </dl>
      <p class="note">El motor corre solo cada día hábil a las 18:40 y cada sábado con backtest completo. Fuentes: Yahoo Finance, Reserva Federal (FRED), Binance, BYMA vía data912 y SEC. Código: <a href="https://github.com/renzofro-lgtm/asesor-cartera" target="_blank" rel="noopener">github.com/renzofro-lgtm/asesor-cartera</a>.</p>
      <p class="note">Herramienta de análisis, no asesoramiento financiero profesional. Las decisiones son tuyas.</p></div>
  </div>`;
};

// ------------------------------------------------------------------ modal tenencias
function openSetup() {
  const h = loadHoldings();
  const get = (s) => h?.items?.find((i) => i.sym === s)?.qty;
  const spyPx = priceOf('SPY')?.px, btcPx = priceOf('BTC')?.px;
  const extra = (h?.items || []).filter((i) => i.sym !== 'SPY' && i.sym !== 'BTC');
  const m = $('#modal');
  m.innerHTML = `<div class="box" role="dialog" aria-modal="true" aria-labelledby="mt">
    <h2 id="mt">Tus tenencias</h2>
    <p class="muted small">Ingresá cantidades, no montos: así el valor se actualiza solo con los precios en vivo.</p>
    <div class="form">
      <label><span>CEDEARs de SPY<small>${spyPx ? 'Hoy US$ ' + n(spyPx, 2) + ' c/u (dólar MEP)' : ''}</small></span><input class="in num" id="f-SPY" inputmode="decimal" value="${get('SPY') ?? (spyPx ? Math.round(10000 / spyPx) : '')}"></label>
      <label><span>Bitcoin (BTC)<small>${btcPx ? 'Hoy US$ ' + n(btcPx, 0) : ''}</small></span><input class="in num" id="f-BTC" inputmode="decimal" value="${get('BTC') ?? (btcPx ? (1700 / btcPx).toFixed(6) : '')}"></label>
      ${extra.map((i) => `<label><span>${esc(i.sym)}<small>${i.kind === 'crypto' ? 'cripto' : 'CEDEAR'}</small></span><input class="in num" data-extra="${esc(i.sym)}" data-kind="${i.kind}" value="${i.qty}"></label>`).join('')}
      <label><span>Agregar otro activo<small>Ticker de CEDEAR (ej. GLD) o cripto (ej. ETH)</small></span><input class="in" id="f-new" placeholder="ticker" style="text-transform:uppercase"></label>
    </div>
    <p class="note">${h ? '' : 'Precargué valores aproximados a partir de lo que me contaste (unos US$ 10.000 en SPY y US$ 1.700 en BTC). Corregilos con tus cantidades exactas.'}</p>
    <div class="row" style="justify-content:flex-end;margin-top:16px"><button class="btn" data-act="close">Cancelar</button><button class="btn primary" data-act="save">Guardar</button></div>
  </div>`;
  m.hidden = false;
  $('#f-SPY').focus();
}
function saveSetup() {
  const num = (v) => { const x = parseFloat(String(v).replace(/\./g, '').replace(',', '.')); return isFinite(x) && x > 0 ? x : 0; };
  const numBtc = (v) => { const x = parseFloat(String(v).replace(',', '.')); return isFinite(x) && x > 0 ? x : 0; };
  const items = [];
  const spy = num($('#f-SPY').value), btc = numBtc($('#f-BTC').value);
  if (spy) items.push({ sym: 'SPY', qty: spy, kind: 'cedear' });
  if (btc) items.push({ sym: 'BTC', qty: btc, kind: 'crypto' });
  document.querySelectorAll('[data-extra]').forEach((i) => { const q = numBtc(i.value); if (q) items.push({ sym: i.dataset.extra, qty: q, kind: i.dataset.kind }); });
  const nw = $('#f-new').value.trim().toUpperCase();
  if (nw) {
    const isC = (S.data.universo?.cripto || []).some((r) => r.base === nw);
    if (!items.some((i) => i.sym === nw)) items.push({ sym: nw, qty: 0, kind: isC ? 'crypto' : 'cedear' });
  }
  saveHoldings({ items, updated: new Date().toISOString() });
  $('#modal').hidden = true;
  if (nw) { openSetup(); return; }
  loadLive().then(() => { setStatus(); render(); });
  render();
}

// ------------------------------------------------------------------ router
const TITLES = {
  inicio: ['Inicio', () => `Hoy, ${new Date().toLocaleDateString('es-AR', { weekday: 'long', day: 'numeric', month: 'long' })}`],
  decision: ['Decisión de la semana', () => 'Qué hacer y por qué'],
  riesgo: ['Riesgo', () => 'Qué tan expuesta está tu cartera'],
  oportunidades: ['Oportunidades', () => 'Todo lo que se puede comprar en Bull Market y Binance'],
  mercado: ['Mercado', () => 'Regímenes y termómetro macro'],
  laboratorio: ['Laboratorio', () => 'Cómo piensa el modelo'],
  ajustes: ['Ajustes', () => 'Tenencias y datos'],
};
function render() {
  const r = S.route in VIEWS ? S.route : 'inicio';
  document.querySelectorAll('[data-nav]').forEach((a) => a.classList.toggle('on', a.dataset.nav === r));
  $('#page-title').textContent = TITLES[r][0];
  $('#page-sub').textContent = TITLES[r][1]();
  $('#view').innerHTML = VIEWS[r]();
  if (VIEWS[r].after) VIEWS[r].after();
  tip.hide();
}
window.addEventListener('hashchange', () => { S.route = location.hash.slice(1) || 'inicio'; render(); window.scrollTo(0, 0); });
document.addEventListener('click', (e) => {
  const go = e.target.closest('[data-go]'); if (go) { location.hash = go.dataset.go; return; }
  const act = e.target.closest('[data-act]'); if (!act) return;
  if (act.dataset.act === 'setup') openSetup();
  if (act.dataset.act === 'close') $('#modal').hidden = true;
  if (act.dataset.act === 'save') saveSetup();
});
document.addEventListener('keydown', (e) => { if (e.key === 'Escape') $('#modal').hidden = true; });
let rz; window.addEventListener('resize', () => { clearTimeout(rz); rz = setTimeout(render, 150); });

(async function init() {
  S.route = location.hash.slice(1) || 'inicio';
  try { await loadData(); } catch (e) { $('#view').innerHTML = '<div class="card"><b>No se pudieron cargar los datos del motor.</b><p class="muted">Revisá tu conexión y recargá.</p></div>'; return; }
  render();
  await loadLive();
  setStatus();
  render();
  if (!loadHoldings()) openSetup();
  setInterval(async () => { await loadLive(); setStatus(); if (!['oportunidades'].includes(S.route) && $('#modal').hidden) render(); }, 60000);
  if ('serviceWorker' in navigator) navigator.serviceWorker.register('sw.js').catch(() => {});
})();
