/* 融科供应商智能驾驶舱 — map, metrics, ranking, graph, profile and Q&A, all linked through one filter state.
   Data: /suppliers/cockpit/data/ (scoped to the signed-in account). CSP: no inline styles; tooltips use classes. */
'use strict';
(function () {
  const root = document.querySelector('[data-cockpit]');
  if (!root) return;
  if (!window.echarts) { root.classList.add('ck-failed'); return; }
  const $ = (s, el) => (el || root).querySelector(s);
  const $$ = (s, el) => Array.from((el || root).querySelectorAll(s));
  // The drawer lives on <body>: inside the cockpit's stacking context the sticky top bar would cover it.
  const drawerEl = root.querySelector('[data-drawer]'), maskEl = root.querySelector('[data-drawer-mask]');
  document.body.append(drawerEl, maskEl);
  const drawerBody = drawerEl.querySelector('[data-drawer-body]');
  const esc = v => String(v == null ? '' : v).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  // Two switchable palettes: Claude's classic warm light theme (default) and the original dark data stage.
  const THEMES = {
    light: {
      C: { text: '#3d3929', muted: '#73726c', grid: 'rgba(115,114,108,0.15)', axis: 'rgba(115,114,108,0.35)', teal: '#788c5d', cyan: '#d97757',
        blue: '#6a9bcc', amber: '#d4a27f', rose: '#bf4d43', violet: '#9c8aa5', green: '#5e7046', pink: '#c46a8a' },
      PALETTE: ['#d97757', '#6a9bcc', '#788c5d', '#d4a27f', '#9c8aa5', '#bf4d43', '#c46a8a', '#5e7046', '#b0aea5', '#8f6440'],
      T: { t1: 'rgba(255,255,255,0.97)', t2: 'rgba(217,119,87,.35)', t3: 'rgba(31,30,29,0.225)', t4: '#1f1e1d', t5: '#f5f4ed', t6: 'rgba(120,98,76,0.072)', t7: 'rgba(120,98,76,0.135)', t8: 'rgba(212,162,127,0.28)', t9: 'rgba(212,162,127,0.0)', t10: 'rgba(120,98,76,0.144)', t11: '#f5f4ed', t12: '#b5552f', t13: 'rgba(212,162,127,0.6)', t14: '#f3f1e8', t15: '#ead2c4', t16: '#d97757', t17: '#b5552f', t18: 'rgba(217,119,87,0.0)', t19: '#d97757', t20: '#d4a27f', t21: '#bf4d43', t22: 'rgba(61,57,41,0.38)', t23: '#efece2', t24: 'rgba(217,119,87,.45)', t25: 'rgba(217,119,87,0.35)', t26: '#b7a48d', t27: 'rgba(181,85,47,0.75)', t28: 'rgba(120,140,93,0.25)', t29: 'rgba(115,114,108,0.06)', t30: 'rgba(217,119,87,.6)', t31: 'rgba(31,30,29,0.075)', t32: 'rgba(156,138,165,0.35)', t33: 'rgba(156,138,165,0.0)', t34: 'rgba(115,114,108,0.35)' }
    },
    dark: {
      C: { text: '#dbeafe', muted: '#7f9bbd', grid: 'rgba(96,165,250,.12)', axis: 'rgba(148,184,230,.35)', teal: '#2dd4bf', cyan: '#38bdf8',
        blue: '#3b82f6', amber: '#fbbf24', rose: '#fb7185', violet: '#a78bfa', green: '#34d399', pink: '#f472b6' },
      PALETTE: ['#38bdf8', '#2dd4bf', '#a78bfa', '#fbbf24', '#fb7185', '#34d399', '#60a5fa', '#f472b6', '#facc15', '#22d3ee'],
      T: { t1: 'rgba(6,18,36,.95)', t2: 'rgba(56,189,248,.35)', t3: 'rgba(0,0,0,.45)', t4: '#fff', t5: '#071426', t6: 'rgba(56,189,248,.08)', t7: 'rgba(56,189,248,.15)', t8: 'rgba(251,191,36,.28)', t9: 'rgba(251,191,36,0)', t10: 'rgba(56,189,248,.16)', t11: '#06101f', t12: '#a5f3fc', t13: 'rgba(251,191,36,.6)', t14: '#0f2c52', t15: '#1d4f91', t16: '#2563eb', t17: '#22d3ee', t18: 'rgba(34,211,238,0)', t19: '#22d3ee', t20: '#fbbf24', t21: '#fb7185', t22: 'rgba(219,234,254,.38)', t23: '#0b2140', t24: 'rgba(56,189,248,.45)', t25: 'rgba(14,165,233,.35)', t26: '#155e75', t27: 'rgba(125,211,252,.75)', t28: 'rgba(45,212,191,.25)', t29: 'rgba(148,184,230,.06)', t30: 'rgba(56,189,248,.6)', t31: 'rgba(255,255,255,.3)', t32: 'rgba(167,139,250,.35)', t33: 'rgba(167,139,250,0)', t34: 'rgba(148,184,230,.35)' }
    }
  };
  const THEME_KEY = 'cost.cockpit.theme';
  let themeName = 'light';
  try { if (window.localStorage.getItem(THEME_KEY) === 'dark') themeName = 'dark'; } catch (e) { /* storage blocked: default theme */ }
  let C = THEMES[themeName].C, PALETTE = THEMES[themeName].PALETTE, T = THEMES[themeName].T;
  document.documentElement.dataset.ckTheme = themeName;
  const state = { filters: {}, map: 'china', layer: 'bubble', rank: 'amount', data: null, price: 0, profile: null, optionsLoaded: false };
  const charts = {};
  const drawerCharts = [];
  const csrf = (document.querySelector('[name=csrfmiddlewaretoken]') || {}).value || '';

  const num = v => Number(v || 0);
  const fmt = n => num(n).toLocaleString('zh-CN');
  const wan = v => num(v) / 10000;
  const moneyText = v => { const n = num(v); return n >= 1e8 ? '¥' + (n / 1e8).toFixed(2) + ' 亿' : n >= 1e4 ? '¥' + (n / 1e4).toLocaleString('zh-CN', { maximumFractionDigits: 1 }) + ' 万' : '¥' + n.toLocaleString('zh-CN', { maximumFractionDigits: 2 }); };
  const short = (s, n) => { s = String(s || ''); return s.length > n ? s.slice(0, n) + '…' : s; };
  const tip = (title, rows, note) => '<div class="ck-tip"><b>' + esc(title) + '</b>' + rows.map(r => '<span><i>' + esc(r[0]) + '</i>' + esc(r[1]) + '</span>').join('') + (note ? '<em>' + esc(note) + '</em>' : '') + '</div>';
  let TT, axisBase;
  function themeObjects() {
    TT = { className: 'ck-tooltip', backgroundColor: T.t1, borderColor: T.t2, borderWidth: 1, padding: 0,
    textStyle: { color: C.text }, extraCssText: 'border-radius:10px;box-shadow:0 8px 30px ' + T.t3 + ';' };
    axisBase = { axisLine: { lineStyle: { color: C.axis } }, axisLabel: { color: C.muted, fontSize: 11 }, splitLine: { lineStyle: { color: C.grid } }, axisTick: { show: false } };
  }
  themeObjects();
  function setTheme(name) {
    themeName = name === 'dark' ? 'dark' : 'light';
    C = THEMES[themeName].C; PALETTE = THEMES[themeName].PALETTE; T = THEMES[themeName].T;
    themeObjects();
    document.documentElement.dataset.ckTheme = themeName;
    try { window.localStorage.setItem(THEME_KEY, themeName); } catch (e) { /* not remembered; still applied */ }
    themeLabel();
    // Charts keep the colours they were drawn with: redraw everything from the data already loaded.
    Object.keys(charts).forEach(k => { if (charts[k] && !charts[k].isDisposed()) charts[k].dispose(); delete charts[k]; });
    if (state.data) render(state.data);
    if (state.lastAnswer) renderAnswer(state.lastAnswer);
    if (drawerEl.classList.contains('open') && state.profileId) openProfile(state.profileId);
  }
  function themeLabel() {
    const b = $('[data-action="theme"]');
    if (!b) return;
    const dark = themeName === 'dark';
    b.querySelector('span').textContent = dark ? '浅色' : '深色';
    b.setAttribute('aria-label', dark ? '切换为 Claude 浅色配色' : '切换为深色大屏配色');
    b.setAttribute('aria-pressed', dark ? 'true' : 'false');
  }

  function chart(name, el) {
    if (charts[name] && !charts[name].isDisposed()) return charts[name];
    el = el || $('[data-chart="' + name + '"]');
    if (!el) return null;
    charts[name] = echarts.init(el, null, { renderer: 'canvas' });
    return charts[name];
  }
  function empty(name, text) {
    const c = chart(name);
    if (!c) return;
    c.clear();
    c.setOption({ title: { text: text || '暂无数据', left: 'center', top: 'middle', textStyle: { color: C.muted, fontSize: 13, fontWeight: 'normal' } } });
  }

  // ------------------------------------------------------------------ data
  function query() {
    const p = new URLSearchParams();
    Object.entries(state.filters).forEach(([k, v]) => { if (v) p.set(k, v); });
    return p.toString();
  }
  async function getJSON(url, options) {
    const r = await fetch(url, Object.assign({ credentials: 'same-origin', headers: { Accept: 'application/json' } }, options || {}));
    const body = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(body.error || ('请求失败（' + r.status + '）'));
    return body;
  }
  let loadSeq = 0;
  async function refresh() {
    const seq = ++loadSeq;
    root.classList.add('ck-busy');
    try {
      const data = await getJSON(root.dataset.data + (query() ? '?' + query() : ''));
      if (seq !== loadSeq) return;
      state.data = data;
      if (!state.optionsLoaded) fillOptions(data.options);
      render(data);
    } catch (e) {
      showError(e.message);
    } finally {
      if (seq === loadSeq) { root.classList.remove('ck-busy'); $('[data-loading]').hidden = true; }
    }
  }
  function showError(text) {
    const box = $('[data-chips]');
    box.innerHTML = '<span class="ck-error">' + esc(text) + '</span>';
  }
  function setFilters(patch, replace) {
    state.filters = Object.assign(replace ? {} : state.filters, patch);
    Object.keys(state.filters).forEach(k => { if (!state.filters[k]) delete state.filters[k]; });
    syncControls();
    refresh();
  }
  function fillOptions(opts) {
    state.optionsLoaded = true;
    const years = (opts.years || []).slice().reverse();
    ['year_from', 'year_to'].forEach(k => {
      const sel = $('[data-filter="' + k + '"]');
      years.forEach(y => sel.insertAdjacentHTML('beforeend', '<option value="' + y + '">' + y + '</option>'));
    });
    const lines = $('[data-filter="line"]');
    (opts.lines || []).forEach(l => lines.insertAdjacentHTML('beforeend', '<option value="' + esc(l) + '">' + esc(l) + '</option>'));
  }
  function syncControls() {
    const KPI_TARGET = { quotes: '.ck-prices', located: '.ck-map-panel', extracted: '.ck-trust', verified: '.ck-trust', contracts: '.ck-graph-panel', suppliers: '.ck-graph-panel' };
  $$('[data-kpi]').forEach(card => {
    const target = KPI_TARGET[card.dataset.kpi];
    if (!target) return;
    card.tabIndex = 0; card.classList.add('link');
    const go = () => ($(target) || root).scrollIntoView({ behavior: 'smooth', block: 'center' });
    card.addEventListener('click', go);
    card.addEventListener('keydown', e => { if (e.key === 'Enter') go(); });
  });
  $$('[data-filter]').forEach(sel => { sel.value = state.filters[sel.dataset.filter] || ''; });
  }

  // ------------------------------------------------------------------ render all
  function render(d) {
    renderChips(d);
    renderKpis(d.kpis);
    renderTrust(d.trust || []);
    renderLines(d.lines);
    renderTrend(d.trend);
    renderMap(d.geo);
    renderRegion(d);
    renderRanking(d.ranking);
    renderAlerts(d.alerts);
    renderGraph(d.graph);
    renderConcentration(d.concentration);
    renderBuildings(d.kpis.buildings || []);
    renderPrices(d.prices || []);
    renderNotes(d.notes, d.limited);
  }

  const FILTER_LABEL = { year_from: '起始', year_to: '截止', line: '业务线', province: '省份', district: '区县', supplier: '供应商' };
  function renderChips(d) {
    const box = $('[data-chips]');
    const items = Object.entries(state.filters).map(([k, v]) => {
      let text = v;
      if (k === 'supplier') { const s = (d.ranking || []).find(r => r.id === v); text = s ? s.name : '已选供应商'; }
      return '<button type="button" class="ck-chip" data-clear="' + k + '">' + esc(FILTER_LABEL[k] || k) + '：' + esc(text) + ' <b aria-hidden="true">×</b><span class="sr-only">清除</span></button>';
    });
    box.innerHTML = items.length ? '<span class="ck-chips-label">联动筛选</span>' + items.join('') : '';
  }

  function countUp(el, to, format) {
    const from = num(el.dataset.value || 0);
    el.dataset.value = to;
    const start = performance.now(), dur = 900;
    const step = t => {
      const p = Math.min(1, (t - start) / dur), e = 1 - Math.pow(1 - p, 3);
      el.textContent = format(from + (to - from) * e);
      if (p < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  }
  function kpi(key, value, format, small) {
    const card = $('[data-kpi="' + key + '"]');
    const strong = $('strong', card);
    if (typeof value === 'number' && strong.hasAttribute('data-count')) countUp(strong, value, format); else strong.textContent = value;
    $('small', card).textContent = small;
  }
  function renderKpis(k) {
    const int = v => fmt(Math.round(v));
    const w1 = v => '¥' + v.toLocaleString('zh-CN', { minimumFractionDigits: 1, maximumFractionDigits: 1 }) + '万';
    kpi('suppliers', k.suppliers, int, '档案共 ' + fmt(k.suppliers_total) + ' 家 · ' + k.lines + ' 条业务线');
    kpi('contracts', k.contracts, int, '供应商归属人工确认 ' + fmt(k.contracts_confirmed) + ' 份');
    kpi('extracted', wan(k.extracted_amount), w1, fmt(k.extracted_n) + ' 份可读出金额 · ' + fmt(k.amount_missing_n) + ' 份缺失或待核');
    kpi('verified', wan(k.verified_amount), w1, k.verified_n ? fmt(k.verified_n) + ' 份已核实合同（含有效补充协议）' : '尚无已核实台账合同；核实后在此统计');
    kpi('quotes', k.quote_rows, int, '来自 ' + fmt(k.quote_suppliers) + ' 家供应商合同中的原表报价');
    const loc = $('[data-kpi="located"] strong');
    loc.textContent = k.located + ' / ' + k.suppliers;
    $('[data-kpi="located"] small').textContent = '已确认 ' + k.located_confirmed + ' · 原文提取待确认 ' + (k.located - k.located_confirmed);
    $('[data-kpi="years"] strong').textContent = k.years && k.years.length ? (k.years[0] === k.years[1] ? k.years[0] : k.years[0] + '–' + k.years[1]) : '—';
    $('[data-kpi="years"] small').textContent = k.undated ? k.undated + ' 份合同未注明年份' : '全部合同均有年份';
  }

  function renderTrust(rows) {
    const box = $('[data-trust-rows]');
    box.innerHTML = rows.map(r => {
      const total = r.ok + r.cand + r.miss;
      const seg = (cls, n, text) => n ? '<i class="' + cls + '" data-w="' + (total ? n / total * 100 : 0).toFixed(2) + '" title="' + esc(text + ' ' + fmt(n) + ' ' + r.unit) + '"></i>' : '';
      const part = (cls, n, text) => text ? '<span class="' + cls + '"><b>' + fmt(n) + '</b>' + esc(r.unit + ' ' + text) + '</span>' : '';
      return '<div class="ck-trust-row"><em>' + esc(r.label) + '</em><div class="ck-trust-bar">' + seg('ok', r.ok, r.ok_text) + seg('cand', r.cand, r.cand_text) + seg('miss', r.miss, r.miss_text)
        + (total ? '' : '<i class="miss" data-w="100"></i>') + '</div><div class="ck-trust-parts">' + part('ok', r.ok, r.ok_text) + part('cand', r.cand, r.cand_text) + part('miss', r.miss, r.miss_text) + '</div></div>';
    }).join('');
    $$('.ck-trust-bar i', box).forEach(i => { i.style.width = i.dataset.w + '%'; });
  }

  function renderLines(lines) {
    const c = chart('lines');
    if (!lines.length) return empty('lines');
    // Narrow panels put the legend under the donut; wide ones beside it. The centre label is drawn as the series' own label.
    const narrow = c.getWidth() < 340;
    const total = lines.reduce((a, l) => a + l.contracts, 0);
    c.setOption({
      color: PALETTE,
      tooltip: Object.assign({}, TT, { formatter: p => tip(p.name, [['合同', p.data.contracts + ' 份'], ['供应商', p.data.suppliers + ' 家'], ['合同文本金额', moneyText(p.data.extracted)]], '点击按业务线筛选') }),
      legend: narrow ? { type: 'scroll', orient: 'horizontal', bottom: 0, left: 'center', itemWidth: 8, itemHeight: 8, icon: 'circle', pageIconColor: C.cyan, pageTextStyle: { color: C.muted },
          textStyle: { color: C.text, fontSize: 10.5 }, formatter: name => short(name, 6) }
        : { orient: 'vertical', right: 0, top: 'middle', itemWidth: 9, itemHeight: 9, icon: 'circle', textStyle: { color: C.text, fontSize: 11 },
          formatter: name => { const l = lines.find(x => x.name === name); return short(name, 7) + '  ' + (l ? l.contracts : ''); } },
      title: { text: String(total), subtext: '份合同', left: narrow ? 'center' : '26%', top: narrow ? '30%' : '38%', textAlign: narrow ? 'left' : 'center',
        textStyle: { color: T.t4, fontSize: 18, fontWeight: 600 }, subtextStyle: { color: C.muted, fontSize: 11 }, itemGap: 2 },
      series: [{ type: 'pie', radius: narrow ? ['40%', '60%'] : ['44%', '66%'], center: narrow ? ['50%', '42%'] : ['27%', '50%'], itemStyle: { borderColor: T.t5, borderWidth: 2, borderRadius: 4 },
        label: { show: false }, labelLine: { show: false },
        emphasis: { scale: true, scaleSize: 6 },
        data: lines.map(l => ({ name: l.name, value: l.contracts, contracts: l.contracts, suppliers: l.suppliers, extracted: l.extracted,
          selected: state.filters.line === l.name })), selectedMode: 'single', animationType: 'scale' }]
    }, true);
    c.off('click');
    c.on('click', p => setFilters({ line: state.filters.line === p.name ? '' : p.name }));
  }

  function renderTrend(t) {
    const c = chart('trend');
    if (!t.length) return empty('trend', '当前范围没有带年份的合同');
    c.setOption({
      grid: { left: 40, right: 44, top: 28, bottom: 26 },
      legend: { top: 0, right: 0, textStyle: { color: C.muted, fontSize: 11 }, itemWidth: 10, itemHeight: 8 },
      tooltip: Object.assign({}, TT, { trigger: 'axis', axisPointer: { type: 'shadow', shadowStyle: { color: T.t6 } },
        formatter: ps => { const x = t[ps[0].dataIndex]; return tip(x.year + ' 年', [['合同', x.contracts + ' 份'], ['供应商', x.suppliers + ' 家'], ['合同文本金额', moneyText(x.extracted)], ['正式金额', moneyText(x.verified)]], '点击筛选该年'); } }),
      xAxis: Object.assign({ type: 'category', data: t.map(x => String(x.year)) }, axisBase, { splitLine: { show: false } }),
      yAxis: [Object.assign({ type: 'value', name: '份', nameTextStyle: { color: C.muted, fontSize: 10 } }, axisBase),
        Object.assign({ type: 'value', name: '万元', nameTextStyle: { color: C.muted, fontSize: 10 } }, axisBase, { splitLine: { show: false } })],
      series: [
        { name: '合同份数', type: 'bar', barMaxWidth: 16, data: t.map(x => x.contracts),
          itemStyle: { borderRadius: [3, 3, 0, 0], color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [{ offset: 0, color: C.cyan }, { offset: 1, color: T.t7 }]) } },
        { name: '合同文本金额', type: 'line', yAxisIndex: 1, smooth: true, symbol: 'circle', symbolSize: 6, data: t.map(x => +wan(x.extracted).toFixed(1)),
          lineStyle: { color: C.amber, width: 2 }, itemStyle: { color: C.amber },
          areaStyle: { color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [{ offset: 0, color: T.t8 }, { offset: 1, color: T.t9 }]) } }
      ]
    }, true);
    c.off('click');
    c.on('click', p => { const y = String(t[p.dataIndex].year); setFilters({ year_from: y, year_to: y }); });
  }

  // ------------------------------------------------------------------ map
  // Region centres come from the boundary file in use, so markers share its coordinate system.
  const centers = { china: {}, beijing: {} };
  const LINE_REGIONS = ['境界线'];
  // Every coordinate on the map comes from the official boundary files: a layer that failed its check is not drawn.
  const mapErrors = {};
  async function loadMaps() {
    await Promise.all([['china', root.dataset.geoChina], ['beijing', root.dataset.geoBeijing]].map(async ([name, url]) => {
      try {
        const json = await getJSON(url);
        (json.features || []).forEach(f => { const p = f.properties || {}; if (p.cp && p.name) centers[name][p.name] = p.cp; });
        echarts.registerMap(name, json);
      } catch (e) { mapErrors[name] = e.message; }
    }));
  }
  // Position of a region in the current view: a Beijing district, else its province (both from 天地图 geometry).
  const spot = (cn, name, province) => (!cn && centers.beijing[name]) || centers.china[cn ? (centers.china[name] ? name : province) : province] || null;
  function renderMap(g) {
    const c = chart('map');
    const cn = state.map === 'china';
    $$('[data-attrib]').forEach(el => { el.hidden = el.dataset.attrib !== (cn ? 'china' : 'beijing'); });
    if (mapErrors[cn ? 'china' : 'beijing']) {
      c.clear();
      c.setOption({ title: { text: mapErrors[cn ? 'china' : 'beijing'], left: 'center', top: 'middle', textStyle: { color: C.amber, fontSize: 13, fontWeight: 'normal', width: 480, overflow: 'break' } } });
      return;
    }
    const inBj = p => p.province === '北京市';
    const regions = cn ? g.provinces.map(p => ({ name: p.name, value: p.suppliers, raw: p }))
      : g.points.filter(p => inBj(p) && p.level === 'district').map(p => ({ name: p.name, value: p.suppliers, raw: p }));
    const pts = cn ? g.provinces.map(p => ({ name: p.name, province: p.name, suppliers: p.suppliers, confirmed: p.confirmed, contracts: p.contracts, extracted: p.extracted, top: [] }))
      : g.points.filter(inBj);
    if (cn) pts.forEach(p => { p.top = g.points.filter(x => x.province === p.name).flatMap(x => x.top).slice(0, 6); });
    const placed = list => list.map(p => { const at = spot(cn, p.name, p.province || p.name); return at ? Object.assign({}, p, { lng: at[0], lat: at[1] }) : null; }).filter(Boolean);
    pts.splice(0, pts.length, ...placed(pts));
    const maxS = Math.max(1, ...pts.map(p => p.suppliers));
    const size = n => 8 + Math.sqrt(n / maxS) * 34;
    const sites = placed(g.sites.filter(s => cn || inBj(s)));
    // Flows: national view joins provinces, the Beijing view joins districts; ends without a position are dropped.
    const agg = {};
    g.flows.filter(f => cn ? f.from_province !== f.to_province : f.from_province === '北京市' && f.to_province === '北京市').forEach(f => {
      const fromName = cn ? f.from_province : f.from, toName = cn ? f.to_province : f.to;
      const a = spot(cn, fromName, f.from_province), b = spot(cn, toName, f.to_province);
      if (!a || !b || fromName === toName) return;
      const key = fromName + '>' + toName;
      agg[key] = agg[key] || { from: fromName, to: toName, coords: [a, b], contracts: 0, extracted: 0, suppliers: 0 };
      agg[key].contracts += f.contracts; agg[key].extracted += num(f.extracted); agg[key].suppliers += f.suppliers;
    });
    const flows = Object.values(agg);
    const maxV = Math.max(1, ...regions.map(r => r.value));
    const series = [{ type: 'map', map: cn ? 'china' : 'beijing', geoIndex: 0, data: regions }];
    const layer = state.layer;
    const cue = name => cn ? (name === '北京市' ? '点击查看北京区县' : '点击筛选该省（省级，不再下钻）') : '点击筛选该区';
    const ptTip = p => !p ? '' : tip(p.name, [['供应商', p.suppliers + ' 家'], ['其中已确认', p.confirmed + ' 家'], ['合同', p.contracts + ' 份'], ['合同文本金额', moneyText(p.extracted)]],
      (p.top && p.top.length ? '主要：' + p.top.slice(0, 4).join('、') + '。' : '') + cue(p.name));
    if (layer === 'heat') {
      series.push({ type: 'heatmap', coordinateSystem: 'geo', pointSize: cn ? 18 : 30, blurSize: cn ? 22 : 36, data: pts.map(p => [p.lng, p.lat, p.suppliers]) });
    } else {
      series.push({ name: '待确认', type: 'scatter', coordinateSystem: 'geo', symbol: 'circle', zlevel: 2,
        data: pts.map(p => ({ name: p.name, value: [p.lng, p.lat, p.suppliers], raw: p, symbolSize: size(p.suppliers) })),
        itemStyle: { color: T.t10, borderColor: C.cyan, borderWidth: 1.5, borderType: 'dashed' }, emphasis: { itemStyle: { color: T.t2 } }, tooltip: { formatter: x => ptTip(x.data.raw) } });
      series.push({ name: '已确认', type: 'effectScatter', coordinateSystem: 'geo', zlevel: 3, rippleEffect: { scale: 3, brushType: 'stroke' },
        data: pts.filter(p => p.confirmed).map(p => ({ name: p.name, value: [p.lng, p.lat, p.confirmed], raw: p, symbolSize: Math.max(7, size(p.confirmed) * .6) })),
        itemStyle: { color: C.teal, shadowBlur: 12, shadowColor: C.teal }, tooltip: { formatter: x => ptTip(x.data.raw) } });
      if (layer === 'bubble') {
        series.push({ type: 'scatter', coordinateSystem: 'geo', zlevel: 2, symbolSize: 0, silent: true,
          data: pts.slice(0, cn ? 6 : 8).map(p => ({ name: p.name, value: [p.lng, p.lat, p.suppliers] })), labelLayout: { hideOverlap: true },
          label: { show: true, position: 'right', distance: 10, color: T.t4, fontSize: 11, fontWeight: 600, textBorderColor: T.t11, textBorderWidth: 3, formatter: x => x.name + ' ' + x.value[2] + '家' } });
      }
    }
    if (layer === 'flow') {
      const maxC = Math.max(1, ...flows.map(f => f.contracts));
      series.push({ type: 'lines', coordinateSystem: 'geo', zlevel: 4, effect: { show: true, period: 4, trailLength: .45, symbol: 'arrow', symbolSize: 6, color: T.t12 },
        lineStyle: { color: C.teal, opacity: .55, curveness: .28 },
        data: flows.map(f => ({ coords: f.coords, raw: f, lineStyle: { width: 1 + f.contracts / maxC * 4 } })),
        tooltip: { formatter: x => tip((x.data.raw.from) + ' → ' + x.data.raw.to, [['合同', x.data.raw.contracts + ' 份'], ['供应商', x.data.raw.suppliers + ' 家'], ['合同文本金额', moneyText(x.data.raw.extracted)]], '供应商所在地 → 合同工程地点（均有原件依据）') } });
    }
    series.push({ name: '项目地点', type: 'scatter', coordinateSystem: 'geo', zlevel: 5, symbol: 'pin', symbolSize: 26, symbolOffset: [0, '-40%'],
      itemStyle: { color: C.amber, shadowBlur: 10, shadowColor: T.t13 },
      data: sites.map(s => ({ name: s.name, value: [s.lng, s.lat, s.contracts], raw: s })),
      tooltip: { formatter: x => tip('项目实施地点 · ' + x.data.raw.name, [['合同', x.data.raw.contracts + ' 份'], ['合同文本金额', moneyText(x.data.raw.extracted)]], '原文：' + (x.data.raw.examples || []).slice(0, 2).join('；') + '。' + cue(cn ? x.data.raw.province : x.data.raw.name)) } });
    const visual = [{ type: 'continuous', min: 0, max: maxV, seriesIndex: 0, calculable: false, left: 12, bottom: 12, itemWidth: 10, itemHeight: 90,
      text: ['多', '少'], textStyle: { color: C.muted, fontSize: 10 }, inRange: { color: [T.t14, T.t15, T.t16, T.t17] } }];
    if (layer === 'heat') visual.push({ type: 'continuous', min: 0, max: Math.max(...pts.map(p => p.suppliers), 1), seriesIndex: 1, show: false, inRange: { color: [T.t18, T.t19, T.t20, T.t21] } });
    c.setOption({
      tooltip: Object.assign({}, TT, { formatter: p => p.seriesType === 'map' ? (LINE_REGIONS.includes(p.name) ? '' : p.data && p.data.raw ? ptTip(p.data.raw) : tip(p.name, [['供应商', '暂无有地域依据的供应商']])) : '' }),
      visualMap: visual,
      // The official map is shown whole: South China Sea at its true extent, never cropped or rearranged.
      geo: Object.assign({ map: cn ? 'china' : 'beijing', roam: true, scaleLimit: { min: .8, max: 8 }, layoutCenter: ['50%', '50%'], zoom: 1, layoutSize: cn ? '94%' : '96%' }, {
        label: { show: !cn, color: T.t22, fontSize: 10 },
        itemStyle: { areaColor: T.t23, borderColor: T.t24, borderWidth: .8, shadowColor: T.t25, shadowBlur: 12 },
        emphasis: { label: { show: true, color: T.t4 }, itemStyle: { areaColor: T.t26 } }, select: { disabled: true },
        regions: LINE_REGIONS.map(name => ({ name, silent: true, label: { show: false }, emphasis: { disabled: true }, itemStyle: { borderColor: T.t27, borderWidth: 1 } }))
          .concat([cn ? state.filters.province : state.filters.district].filter(Boolean).map(name => ({ name, itemStyle: { borderColor: C.amber, borderWidth: 2, shadowColor: T.t13, shadowBlur: 14 } }))) }),
      series
    }, true);
    c.off('click');
    c.on('click', p => {
      // A work-site pin sits on its region: clicking it acts as clicking that province (national) or district (Beijing).
      const site = p.seriesName === '项目地点' && p.data && p.data.raw;
      const name = site ? (cn ? site.province : (centers.beijing[site.name] ? site.name : '')) : p.name || (p.data && p.data.name);
      if (!name || LINE_REGIONS.includes(name)) return;
      if (cn) {
        if (name === '北京市') { state.map = 'beijing'; segOn('map', 'beijing'); setFilters({ province: '北京市', district: '' }); }
        else if (state.filters.province === name) setFilters({ province: '', district: '' });
        else if (!g.provinces.some(x => x.name === name)) showRegionNote(name);
        else setFilters({ province: name, district: '' });
      } else {
        setFilters({ province: '北京市', district: state.filters.district === name ? '' : name });
      }
    });
    const cov = g.coverage;
    $('[data-coverage]').textContent = '已上图 ' + cov.located + '/' + cov.suppliers + ' 家（已确认 ' + cov.confirmed + '）· ' + cov.unlocated + ' 家无地域依据未上图 · 工程地点 ' + cov.sites + ' 份合同';
  }
  // 地区概览: the selected province (or Beijing district) from the same filtered, permission-scoped data as every panel.
  function showRegionNote(name) {
    const box = $('[data-region]');
    box.hidden = false;
    box.innerHTML = '<header><b>' + esc(name) + '</b><button type="button" class="ck-x small" data-region-close aria-label="关闭">×</button></header><p class="ck-empty">暂无有地域依据的供应商（信用代码、合同地址或档案登记），未作筛选。</p>';
  }
  function renderRegion(d) {
    const box = $('[data-region]');
    const f = state.filters;
    const name = f.district || f.province;
    if (!name) { box.hidden = true; box.innerHTML = ''; return; }
    const k = d.kpis, rows = d.ranking || [];
    // Counts come from the uncapped metrics; the ranking list itself is limited to the top 60.
    const confirmed = k.located_confirmed, pending = k.located - k.located_confirmed;
    const ys = k.years && k.years.length ? (k.years[0] === k.years[1] ? k.years[0] + ' 年' : k.years[0] + '–' + k.years[1] + ' 年') : '年份未注明';
    const level = f.district ? '区县' : f.province === '北京市' ? '直辖市 · 可查看区县' : '省级 · 不再下钻';
    box.hidden = false;
    box.innerHTML = '<header><div><b>' + esc(name) + '</b><small>' + level + '</small></div><button type="button" class="ck-x small" data-clear="' + (f.district ? 'district' : 'province') + '" aria-label="清除地区筛选">×</button></header>'
      + '<div class="ck-region-kpis"><div><span>供应商</span><b>' + fmt(k.suppliers) + '</b><small>地域已确认 ' + confirmed + ' · 待确认 ' + pending + '</small></div>'
      + '<div><span>合同（项目）</span><b>' + fmt(k.contracts) + '</b><small>' + ys + '</small></div>'
      + '<div><span>合同文本金额</span><b>' + moneyText(k.extracted_amount) + '</b><small>未核实 · ' + k.extracted_n + ' 份可读出</small></div>'
      + '<div><span>正式金额</span><b>' + moneyText(k.verified_amount) + '</b><small>' + k.verified_n + ' 份已核实</small></div></div>'
      + (d.lines.length ? '<p class="ck-region-lines">主要业务线：' + d.lines.slice(0, 3).map(l => esc(l.name) + ' ' + l.contracts + ' 份').join('，') + '</p>' : '')
      + '<ol class="ck-region-list">' + rows.slice(0, 12).map(r => '<li><button type="button" data-region-sid="' + esc(r.id) + '"><span>' + esc(short(r.name.replace(/有限公司|有限责任公司/g, ''), 14)) + '</span><em>' + r.contracts + ' 份 · ' + moneyText(r.extracted) + '</em>'
        + '<i class="' + (r.place_state === 'confirmed' ? 'ok' : 'cand') + '">' + (r.place_state === 'confirmed' ? '已确认' : '待确认') + '</i></button></li>').join('') + '</ol>'
      + (k.suppliers > 12 ? '<p class="ck-note">另有 ' + (k.suppliers - Math.min(12, rows.length)) + ' 家，按金额见右侧排行榜</p>' : '')
      + '<p class="ck-note">供应商按所在地筛选；地域依据见画像中的“地域证据”。</p>';
    $$('[data-region-sid]', box).forEach(b => b.addEventListener('click', () => openProfile(b.dataset.regionSid)));
  }

  function segOn(kind, value) { $$('[data-' + kind + ']').forEach(b => b.classList.toggle('on', b.dataset[kind] === value)); }

  // ------------------------------------------------------------------ ranking / alerts
  function renderRanking(rows) {
    const c = chart('ranking');
    const byCount = state.rank === 'count';
    const top = rows.slice().sort((a, b) => byCount ? b.contracts - a.contracts || num(b.extracted) - num(a.extracted) : num(b.extracted) - num(a.extracted)).slice(0, 10).reverse();
    if (!top.length) return empty('ranking');
    c.setOption({
      grid: { left: 8, right: 56, top: 6, bottom: 4, containLabel: true },
      tooltip: Object.assign({}, TT, { formatter: p => { const r = top[p.dataIndex]; return tip(r.name, [['合同', r.contracts + ' 份'], ['合同文本金额', moneyText(r.extracted)], ['正式金额', moneyText(r.verified)], ['所在地', r.place ? r.place + (r.place_state === 'confirmed' ? '（已确认）' : '（原文提取·待确认）') : '无依据'], ['合作年份', r.first ? r.first + '–' + r.last : '—']], '点击查看全景画像'); } }),
      xAxis: { type: 'value', show: false },
      yAxis: Object.assign({ type: 'category', data: top.map(r => short(r.name.replace(/有限公司|有限责任公司|股份/g, ''), 9)) }, axisBase, { axisLabel: { color: C.text, fontSize: 11 } }),
      series: [{ type: 'bar', barWidth: 10, data: top.map(r => byCount ? r.contracts : +wan(r.extracted).toFixed(1)),
        itemStyle: { borderRadius: 5, color: new echarts.graphic.LinearGradient(0, 0, 1, 0, [{ offset: 0, color: T.t28 }, { offset: 1, color: C.teal }]) },
        label: { show: true, position: 'right', color: C.text, fontSize: 11, formatter: p => byCount ? p.value + ' 份' : p.value + ' 万' },
        showBackground: true, backgroundStyle: { color: T.t29, borderRadius: 5 } }]
    }, true);
    c.off('click');
    c.on('click', p => openProfile(top[p.dataIndex].id));
  }

  const LEVEL = { high: '高', medium: '中', info: '提示' };
  function renderAlerts(items) {
    const box = $('[data-alerts]');
    if (!items.length) { box.innerHTML = '<li class="ck-empty">当前范围未发现需要关注的情况</li>'; return; }
    box.innerHTML = items.map((a, i) => '<li class="lv-' + a.level + '"><span class="ck-lv">' + LEVEL[a.level] + '</span><div><b>' + esc(a.title) + '</b><p>' + esc(a.detail) + '</p><small>依据：' + esc(a.basis) + '</small></div>'
      + (a.action && (a.action.type !== 'link' || a.action.url) ? '<button type="button" class="ck-btn ghost small" data-alert="' + i + '">查看</button>' : '') + '</li>').join('');
    $$('[data-alert]', box).forEach(btn => btn.addEventListener('click', () => {
      const a = items[+btn.dataset.alert].action;
      if (a.type === 'filter') setFilters({ line: a.line || '', supplier: a.supplier || '' });
      else if (a.type === 'supplier') openProfile(a.id);
      else if (a.type === 'panel') ($('.ck-' + (a.target === 'prices' ? 'prices' : 'conc')) || root).scrollIntoView({ behavior: 'smooth', block: 'center' });
      else if (a.type === 'link' && a.url) window.location.href = a.url;
    }));
  }

  // ------------------------------------------------------------------ graph
  function renderGraph(g) {
    const c = chart('graph');
    $('[data-action="graph-reset"]').hidden = !g.focus;
    $('[data-graph-note]').textContent = g.focus ? '聚焦：该供应商的合同、业务线、所在地及同项目合作方；点击合同打开原始记录' : '供应商 · 业务线 · 所在地；点击供应商展开合同与同项目合作方';
    if (!g.nodes.length) return empty('graph');
    const maxV = Math.max(1, ...g.nodes.filter(n => n.category === 0).map(n => n.value || 0));
    const sizeOf = n => n.category === 0 ? 12 + Math.sqrt((n.value || 0) / maxV) * 40 : n.category === 1 ? 16 + Math.min(30, Math.sqrt(n.value || 1) * 3) : n.category === 2 ? 14 : 8 + Math.min(20, Math.sqrt((n.value || 0) / 1e4));
    const colors = [C.cyan, C.violet, C.amber, C.teal];
    c.setOption({
      color: colors,
      legend: [{ data: g.categories, bottom: 4, textStyle: { color: C.muted, fontSize: 11 }, itemWidth: 10, itemHeight: 10, icon: 'circle' }],
      tooltip: Object.assign({}, TT, { formatter: p => {
        if (p.dataType === 'edge') return tip(p.data.label || '关联', []);
        const n = p.data;
        const rows = n.category === 0 ? [['合同', (n.contracts || 0) + ' 份'], ['合同文本金额', moneyText(n.value)]] : n.category === 3 ? [['年份', n.year || '—'], ['合同文本金额', n.value ? moneyText(n.value) : '未读出']] : [];
        return tip(n.name, rows, n.category === 0 ? '点击聚焦该供应商' : n.category === 3 && n.url ? '点击打开历史合同记录' : n.category === 1 ? '点击按业务线筛选' : '');
      } }),
      series: [{ type: 'graph', layout: 'force', roam: true, draggable: true, categories: g.categories.map((name, i) => ({ name, itemStyle: { color: colors[i] } })),
        force: { repulsion: g.focus ? 160 : 110, edgeLength: g.focus ? [50, 140] : [40, 120], gravity: .08, friction: .2 },
        emphasis: { focus: 'adjacency', lineStyle: { width: 3 } },
        label: { show: true, color: C.text, fontSize: 10, position: 'right', formatter: p => (p.data.category === 0 && sizeOf(p.data) > 22) || p.data.category === 1 || p.data.category === 2 || g.focus ? short(p.data.name.replace(/有限公司|有限责任公司/g, ''), 10) : '' },
        lineStyle: { color: 'source', opacity: .35, curveness: .12 },
        data: g.nodes.map(n => Object.assign({}, n, { symbolSize: sizeOf(n), itemStyle: n.category === 0 ? { shadowBlur: 14, shadowColor: T.t30 } : undefined })),
        links: g.links.map(l => Object.assign({}, l, { lineStyle: { width: Math.min(4, .8 + (l.value || 1) * .25), type: l.dashed ? 'dashed' : 'solid' } }))
      }]
    }, true);
    c.off('click');
    c.on('click', p => {
      if (p.dataType !== 'node') return;
      const n = p.data;
      if (n.category === 0) { setFilters({ supplier: n.sid }); openProfile(n.sid); }
      else if (n.category === 1) setFilters({ line: n.line });
      else if (n.category === 2) setFilters(n.district ? { province: n.place, district: n.district } : { province: n.place });
      else if (n.category === 3 && n.url) window.open(n.url, '_blank', 'noopener');
    });
  }

  // ------------------------------------------------------------------ concentration / buildings
  function renderConcentration(cn) {
    $('[data-conc-basis]').textContent = cn ? '依据：' + cn.basis : '';
    if (!cn) { empty('hhi', '无可读出金额的合同'); $('[data-conc]').innerHTML = ''; empty('lorenz', ''); return; }
    const level = { high: ['高度集中', C.rose], medium: ['中度集中', C.amber], low: ['较分散', C.green] }[cn.level];
    chart('hhi').setOption({
      series: [{ type: 'gauge', min: 0, max: 5000, startAngle: 210, endAngle: -30, radius: '96%', center: ['50%', '58%'], splitNumber: 5,
        axisLine: { lineStyle: { width: 8, color: [[.3, C.green], [.5, C.amber], [1, C.rose]] } },
        pointer: { width: 3, length: '60%', itemStyle: { color: C.text } }, axisTick: { show: false }, splitLine: { length: 6, lineStyle: { color: T.t31 } },
        axisLabel: { color: C.muted, fontSize: 9, distance: 10 }, anchor: { show: true, size: 6, itemStyle: { color: C.text } },
        title: { show: true, offsetCenter: [0, '78%'], color: C.muted, fontSize: 11 },
        detail: { valueAnimation: true, offsetCenter: [0, '40%'], color: level[1], fontSize: 18, fontWeight: 600, formatter: v => 'HHI ' + Math.round(v) },
        data: [{ value: num(cn.hhi), name: level[0] }] }]
    }, true);
    $('[data-conc]').innerHTML = [['前1家', cn.top1 + '%'], ['前3家', cn.top3 + '%'], ['前5家', cn.top5 + '%'], ['覆盖80%金额', cn.n80 + ' 家']]
      .map(x => '<div><span>' + x[0] + '</span><b>' + x[1] + '</b></div>').join('');
    chart('lorenz').setOption({
      grid: { left: 34, right: 10, top: 12, bottom: 22 },
      tooltip: Object.assign({}, TT, { trigger: 'axis', formatter: ps => tip('前 ' + ps[0].axisValue + ' 家供应商', [['累计金额占比', ps[0].value + '%']]) }),
      xAxis: Object.assign({ type: 'category', data: cn.lorenz.map(x => x.rank), boundaryGap: false }, axisBase, { splitLine: { show: false } }),
      yAxis: Object.assign({ type: 'value', max: 100, axisLabel: { color: C.muted, fontSize: 10, formatter: '{value}%' } }, axisBase),
      series: [{ type: 'line', smooth: true, symbol: 'none', data: cn.lorenz.map(x => num(x.cum)), lineStyle: { color: C.violet, width: 2 },
        areaStyle: { color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [{ offset: 0, color: T.t32 }, { offset: 1, color: T.t33 }]) },
        markLine: { silent: true, symbol: 'none', lineStyle: { color: C.amber, type: 'dashed' }, label: { color: C.amber, fontSize: 10, formatter: '80%' }, data: [{ yAxis: 80 }] } }]
    }, true);
  }
  function renderBuildings(b) {
    const c = chart('buildings');
    if (!b.length) return empty('buildings');
    c.setOption({
      grid: { left: 46, right: 40, top: 6, bottom: 6 },
      tooltip: Object.assign({}, TT, { formatter: p => tip(p.name, [['合同', p.value + ' 份']], p.name === '未注明' ? '资料中未识别出楼栋' : '一份合同可涉及多个楼栋') }),
      xAxis: { type: 'value', show: false },
      yAxis: Object.assign({ type: 'category', data: b.map(x => x.name), inverse: true }, axisBase, { axisLabel: { color: C.text, fontSize: 12 } }),
      series: [{ type: 'bar', barWidth: 12, data: b.map((x, i) => ({ value: x.contracts, itemStyle: { color: x.name === '未注明' ? T.t34 : PALETTE[i] } })),
        itemStyle: { borderRadius: 6 }, label: { show: true, position: 'right', color: C.text, fontSize: 11, formatter: '{c} 份' } }]
    }, true);
  }

  // ------------------------------------------------------------------ prices
  function renderPrices(items) {
    const list = $('[data-prices]');
    if (!items.length) { list.innerHTML = '<p class="ck-empty">当前范围没有两家以上供应商报过的同名清单项</p>'; empty('price', ''); $('[data-price-evidence]').innerHTML = ''; return; }
    state.price = Math.min(state.price, items.length - 1);
    list.innerHTML = items.map((g, i) => '<button type="button" class="' + (i === state.price ? 'on' : '') + (g.suspect ? ' suspect' : '') + '" data-price="' + i + '"><b>' + esc(short(g.item, 18)) + '</b><span>' + esc(g.unit) + ' · ' + g.suppliers + ' 家</span><em>' + g.ratio + '×</em></button>').join('');
    $$('[data-price]', list).forEach(b => b.addEventListener('click', () => { state.price = +b.dataset.price; renderPrices(items); }));
    const g = items[state.price];
    const c = chart('price');
    c.setOption({
      title: { text: g.item + '（' + g.unit + '）', subtext: (g.suspect ? '相差超过 10 倍：多为规格或计量口径不同，请核对原表 · ' : '') + '中位单价，竖线为该供应商最低–最高报价', left: 0, top: 0,
        textStyle: { color: C.text, fontSize: 13 }, subtextStyle: { color: g.suspect ? C.amber : C.muted, fontSize: 11 } },
      grid: { left: 60, right: 16, top: 58, bottom: 40 },
      tooltip: Object.assign({}, TT, { trigger: 'axis', formatter: ps => { const e = g.entries[ps[0].dataIndex]; return tip(e.supplier, [['中位单价', '¥' + e.median], ['区间', '¥' + e.min + ' ～ ¥' + e.max], ['报价行', e.n + ' 行'], ['规格', e.specs.join('；') || '—']]); } }),
      xAxis: Object.assign({ type: 'category', data: g.entries.map(e => short(e.supplier.replace(/有限公司|有限责任公司/g, ''), 8)) }, axisBase, { axisLabel: { color: C.text, fontSize: 11, interval: 0 } }),
      yAxis: Object.assign({ type: 'value', name: '元', nameTextStyle: { color: C.muted } }, axisBase),
      series: [
        { type: 'bar', barMaxWidth: 34, data: g.entries.map((e, i) => ({ value: num(e.median), itemStyle: { color: i === 0 ? C.green : i === g.entries.length - 1 ? C.rose : C.cyan } })),
          itemStyle: { borderRadius: [4, 4, 0, 0] }, label: { show: true, position: 'top', color: C.text, fontSize: 11, formatter: p => '¥' + fmt(p.value) } },
        { type: 'custom', renderItem: (params, api) => { const lo = api.coord([api.value(0), api.value(1)]), hi = api.coord([api.value(0), api.value(2)]);
            return { type: 'group', children: [{ type: 'line', shape: { x1: lo[0], y1: lo[1], x2: hi[0], y2: hi[1] }, style: { stroke: C.amber, lineWidth: 1.5 } },
              { type: 'line', shape: { x1: lo[0] - 5, y1: lo[1], x2: lo[0] + 5, y2: lo[1] }, style: { stroke: C.amber, lineWidth: 1.5 } },
              { type: 'line', shape: { x1: hi[0] - 5, y1: hi[1], x2: hi[0] + 5, y2: hi[1] }, style: { stroke: C.amber, lineWidth: 1.5 } }] }; },
          data: g.entries.map((e, i) => [i, num(e.min), num(e.max)]), z: 10 }
      ]
    }, true);
    const linkable = !state.data.limited;
    $('[data-price-evidence]').innerHTML = '<h3>原表证据</h3>' + g.entries.map(e => e.evidence.map(ev =>
      '<div class="ck-ev"><b>' + esc(short(e.supplier, 16)) + '</b><span>' + esc(ev.file) + ' · ' + esc(ev.sheet) + ' 第' + ev.row + '行 · 单价 ' + esc(ev.raw) + (ev.year ? ' · ' + ev.year + '年' : '') + '</span>'
      + (linkable ? '<a href="/price-candidates/native-excel/row/' + esc(ev.id) + '/" target="_blank" rel="noopener">原表行 →</a>' : '') + '</div>').join('')).join('');
  }

  function renderNotes(notes, limited) {
    const box = document.querySelector('[data-notes]');
    if (!box || !notes) return;
    box.innerHTML = '<h2>数据口径</h2><ul>' + Object.values(notes).map(n => '<li>' + esc(n) + '</li>').join('') + (limited ? '<li>当前账号只看到资料授权范围内、全部原件均可查看的合同。</li>' : '') + '</ul>';
  }

  // ------------------------------------------------------------------ profile drawer
  async function openProfile(id) {
    state.profileId = id;
    const drawer = drawerEl, body = drawerBody;
    drawer.classList.add('open'); drawer.setAttribute('aria-hidden', 'false'); maskEl.hidden = false;
    body.innerHTML = '<div class="ck-drawer-loading">正在读取供应商全景画像…</div>';
    try {
      const p = await getJSON(root.dataset.profile.replace('00000000-0000-0000-0000-000000000000', id));
      state.profile = p;
      body.innerHTML = profileHTML(p);
      body.scrollTop = 0;
      body.focus({ preventScroll: true });
      bindProfile(p, body);
    } catch (e) { body.innerHTML = '<div class="ck-drawer-loading">' + esc(e.message) + '</div><button type="button" class="ck-btn ghost" data-close>关闭</button>'; $('[data-close]', body).addEventListener('click', closeProfile); }
  }
  function closeProfile() {
    const drawer = drawerEl;
    drawer.classList.remove('open'); drawer.setAttribute('aria-hidden', 'true'); maskEl.hidden = true;
    while (drawerCharts.length) drawerCharts.pop().dispose();
  }
  function profileHTML(p) {
    const m = p.metrics, pl = p.place;
    const metric = (k, v, s) => '<div><span>' + k + '</span><b>' + v + '</b>' + (s ? '<small>' + s + '</small>' : '') + '</div>';
    const mg = p.management;
    const mgHTML = mg ? '<section><h3>制度管理信息</h3><dl class="ck-dl">'
      + '<dt>品类资格</dt><dd>' + (mg.qualifications.length ? mg.qualifications.map(q => esc(q.category) + '（' + esc(q.status) + '，风险' + esc(q.risk) + '）').join('；') : '<span class="muted">未登记</span>') + '</dd>'
      + '<dt>履约评价</dt><dd>' + (mg.evaluations.length ? mg.evaluations.map(e => esc(e.period) + ' ' + esc(e.total) + ' 分 ' + esc(e.grade)).join('；') : '<span class="muted">尚无已确认评价，不显示评分</span>') + '</dd>'
      + '<dt>年度评级</dt><dd>' + (mg.ratings.length ? mg.ratings.map(r => r.year + ' ' + esc(r.grade)).join('；') : '<span class="muted">尚无已生效评级</span>') + '</dd>'
      + '<dt>证照</dt><dd>' + (mg.licenses.length ? mg.licenses.map(l => esc(l.type) + (l.expires ? '（至 ' + esc(l.expires) + '）' : '') + ' ' + esc(l.state)).join('；') : '<span class="muted">未登记</span>') + '</dd>'
      + '</dl></section>' : '';
    return '<header class="ck-pf-head"><div><small>供应商全景画像</small><h2>' + esc(p.name) + '</h2><p>' + esc(p.code) + (p.credit_code ? ' · 信用代码 ' + esc(p.credit_code) : '') + '</p></div><button type="button" class="ck-x" data-close aria-label="关闭">×</button></header>'
      + '<div class="ck-tags">' + p.tags.map(t => '<span>' + esc(t) + '</span>').join('') + '</div>'
      + (pl ? '<p class="ck-place ' + (pl.state === 'confirmed' ? 'ok' : 'pending') + '">📍 ' + esc([pl.province, pl.city !== pl.province ? pl.city : '', pl.district].filter(Boolean).join(' ')) + '<small>' + esc(pl.basis) + (pl.value ? '：' + esc(short(pl.value, 40)) : '') + '</small></p>' : '<p class="ck-place none">暂无地域依据（不按名称推断）</p>')
      + '<div class="ck-pf-metrics">' + metric('历史合同', m.contracts, '归属确认 ' + m.confirmed) + metric('合同文本金额', moneyText(m.extracted), m.extracted_n + ' 份可读出 · 未核实') + metric('正式金额', moneyText(m.verified), m.verified_n + ' 份已核实')
      + metric('合作年份', m.first ? (m.first === m.last ? m.first : m.first + '–' + m.last) : '—') + metric('历史报价', fmt(m.quotes) + ' 行') + metric('楼栋', m.buildings.filter(b => b.name !== '未注明').map(b => b.name).join(' ') || '—') + '</div>'
      + '<div class="ck-pf-charts"><div class="ck-chart" data-pf="yearly"></div><div class="ck-chart" data-pf="lines"></div></div>'
      + '<section><h3>合作时间轴</h3><ol class="ck-timeline">' + p.timeline.map(t => '<li><span class="y">' + (t.year || '—') + '</span><div><b>' + (t.url ? '<a href="' + esc(t.url) + '" target="_blank" rel="noopener">' + esc(t.title) + '</a>' : esc(t.title)) + '</b>'
        + '<small>' + esc(t.line) + (t.buildings.length ? ' · ' + t.buildings.map(b => b + '座').join('') : '') + ' · ' + esc(t.state) + '</small>'
        + '<span class="amt">' + (t.amount ? '¥' + fmt(t.amount) : '<i>' + esc(t.amount_state) + '</i>') + '</span>' + (t.original ? ' <a class="ck-orig" href="' + esc(t.original) + '" target="_blank" rel="noopener">打开原件</a>' : '') + (t.clause ? '<q>' + esc(t.clause) + '</q>' : '') + '</div></li>').join('') + '</ol></section>'
      + (p.comparisons.length ? '<section><h3>与其他供应商的同名清单报价</h3><table class="ck-table"><thead><tr><th>清单项</th><th>单位</th><th>本供应商中位价</th><th>他家区间</th></tr></thead><tbody>'
        + p.comparisons.map(c => { const me = c.entries.find(e => e.supplier_id === p.id) || {}; const others = c.entries.filter(e => e.supplier_id !== p.id).map(e => num(e.median));
          return '<tr><td>' + esc(short(c.item, 16)) + '</td><td>' + esc(c.unit) + '</td><td>¥' + esc(me.median) + '</td><td>¥' + fmt(Math.min(...others)) + ' ～ ¥' + fmt(Math.max(...others)) + '</td></tr>'; }).join('') + '</tbody></table><p class="ck-note">原表提取价格，未审批；规格不同会造成差异。</p></section>' : '')
      + (p.quote_files.length ? '<section><h3>报价来源文件</h3><ul class="ck-files">' + p.quote_files.map(f => '<li>' + (p.url ? '<a href="/price-candidates/native-excel/source/' + esc(f.id) + '/" target="_blank" rel="noopener">' + esc(f.file) + '</a>' : esc(f.file)) + '<span>' + f.rows + ' 行</span></li>').join('') + '</ul></section>' : '')
      + '<section><h3>地域证据</h3>' + (p.locations.length ? '<ul class="ck-locs">' + p.locations.map(l => '<li class="' + esc(l.state_key) + '"><b>' + esc(l.place) + '</b><span>' + esc(l.source) + ' · ' + esc(l.state) + '</span><q>' + esc(short(l.snippet, 90)) + '</q>' + (l.file ? '<small>' + esc(l.file) + ' ' + esc(l.locator) + '</small>' : '') + (l.original ? ' <a class="ck-orig" href="' + esc(l.original) + '" target="_blank" rel="noopener">打开原件</a>' : '') + '</li>').join('') + '</ul>' : '<p class="muted">没有从原件中读到地址或信用代码。</p>')
      + (root.dataset.locations ? '<a class="ck-link" href="' + root.dataset.locations + '?q=' + encodeURIComponent(p.name) + '">确认或补充地域 →</a>' : '') + '</section>'
      + mgHTML
      + '<footer class="ck-pf-foot">' + (p.url ? '<a class="ck-btn" href="' + esc(p.url) + '">打开供应商档案</a>' : '') + (p.history_url ? '<a class="ck-btn ghost" href="' + esc(p.history_url) + '">全部历史合同</a>' : '')
      + '<a class="ck-btn ghost" href="' + root.dataset.assistant + '?q=' + encodeURIComponent('分析供应商' + p.name + '的合作历史、报价水平和需要关注的问题') + '">交给 AI 助手分析</a></footer>'
      + '<p class="ck-note">' + esc(p.notes.amount) + ' ' + esc(p.notes.performance) + '</p>';
  }
  function bindProfile(p, body) {
    $('[data-close]', body).addEventListener('click', closeProfile);
    const ys = p.yearly.filter(y => y.year !== '未注明');
    const y = echarts.init($('[data-pf="yearly"]', body)); drawerCharts.push(y);
    y.setOption({ grid: { left: 34, right: 34, top: 26, bottom: 22 }, title: { text: '年度合作', textStyle: { color: C.muted, fontSize: 11, fontWeight: 'normal' } },
      tooltip: Object.assign({}, TT, { trigger: 'axis', formatter: ps => { const x = ys[ps[0].dataIndex]; return tip(x.year + ' 年', [['合同', x.contracts + ' 份'], ['合同文本金额', moneyText(x.extracted)], ['正式金额', moneyText(x.verified)]]); } }),
      xAxis: Object.assign({ type: 'category', data: ys.map(x => String(x.year)) }, axisBase, { splitLine: { show: false } }),
      yAxis: [Object.assign({ type: 'value', minInterval: 1 }, axisBase), Object.assign({ type: 'value' }, axisBase, { splitLine: { show: false } })],
      series: [{ type: 'bar', barMaxWidth: 14, data: ys.map(x => x.contracts), itemStyle: { color: C.cyan, borderRadius: [3, 3, 0, 0] } },
        { type: 'line', yAxisIndex: 1, smooth: true, data: ys.map(x => +wan(x.extracted).toFixed(1)), itemStyle: { color: C.amber }, lineStyle: { color: C.amber } }] });
    const l = echarts.init($('[data-pf="lines"]', body)); drawerCharts.push(l);
    l.setOption({ color: PALETTE, title: { text: '业务线', textStyle: { color: C.muted, fontSize: 11, fontWeight: 'normal' } },
      tooltip: Object.assign({}, TT, { formatter: x => tip(x.name, [['合同', x.value + ' 份']]) }),
      legend: { bottom: 0, textStyle: { color: C.muted, fontSize: 10 }, itemWidth: 8, itemHeight: 8, icon: 'circle', formatter: n => short(n, 6) },
      series: [{ type: 'pie', radius: ['40%', '64%'], center: ['50%', '46%'], label: { show: false }, data: p.lines.map(x => ({ name: x.name, value: x.contracts })) }] });
  }

  // ------------------------------------------------------------------ Q&A
  async function ask(question) {
    const box = $('[data-answer]');
    box.hidden = false;
    box.innerHTML = '<div class="ck-thinking"><span></span><span></span><span></span> 正在按权限范围计算…</div>';
    try {
      const r = await getJSON(root.dataset.ask, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf, Accept: 'application/json' }, body: JSON.stringify({ question }) });
      renderAnswer(r);
    } catch (e) { box.innerHTML = '<p class="ck-error">' + esc(e.message) + '</p>'; }
  }
  function renderAnswer(r) {
    state.lastAnswer = r;
    const box = $('[data-answer]');
    const t = r.table;
    box.innerHTML = '<header><div><small>' + esc(r.scope) + '</small><h3>' + esc(r.title || '') + '</h3></div><div class="ck-answer-tools">'
      + (hasFilters(r.filters) ? '<button type="button" class="ck-btn small" data-apply>联动到驾驶舱</button>' : '')
      + (r.profile_id ? '<button type="button" class="ck-btn ghost small" data-open-profile>打开画像</button>' : '')
      + '<a class="ck-btn ghost small" href="' + esc(r.assistant_url) + '">在 AI 助手中深入分析</a></div></header>'
      + '<p class="ck-answer-text">' + esc(r.text || '') + '</p>'
      + (r.chart ? '<div class="ck-chart" data-chart="answer"></div>' : '')
      + (t && t.rows && t.rows.length ? '<div class="ck-table-wrap"><table class="ck-table"><thead><tr>' + t.columns.map(c => '<th>' + esc(c) + '</th>').join('') + '</tr></thead><tbody>'
        + t.rows.map((row, i) => '<tr' + (t.ids && t.ids[i] ? ' data-sid="' + esc(t.ids[i]) + '" class="clickable"' : '') + '>' + row.map((cell, j) => '<td>' + (j === 0 && t.links && t.links[i] ? '<a href="' + esc(t.links[i]) + '" target="_blank" rel="noopener">' + esc(cell) + '</a>' : esc(cell)) + '</td>').join('') + '</tr>').join('') + '</tbody></table></div>' : '')
      + (r.evidence && r.evidence.length ? '<div class="ck-evidence"><h3>证据来源</h3>' + r.evidence.map(e => '<div class="ck-ev"><b>' + esc(short(e.label, 30)) + '</b><span>' + esc(e.snippet || '') + '</span>' + (e.url ? '<a href="' + esc(e.url) + '" target="_blank" rel="noopener">原始记录 →</a>' : '') + '</div>').join('') + '</div>' : '')
      + '<p class="ck-note">' + esc(r.program) + '</p>';
    const apply = $('[data-apply]', box);
    if (apply) apply.addEventListener('click', () => {
      const f = r.filters;
      if (f.district || f.province === '北京市') { state.map = 'beijing'; segOn('map', 'beijing'); } else { state.map = 'china'; segOn('map', 'china'); }
      setFilters({ year_from: f.year_from ? String(f.year_from) : '', year_to: f.year_to ? String(f.year_to) : '', line: f.line || '', supplier: f.supplier || '',
                   province: f.province || '', district: f.district || '' }, true);
      root.scrollIntoView({ behavior: 'smooth' });
    });
    const op = $('[data-open-profile]', box);
    if (op) op.addEventListener('click', () => openProfile(r.profile_id));
    $$('tr[data-sid]', box).forEach(tr => tr.addEventListener('click', e => { if (e.target.tagName !== 'A') openProfile(tr.dataset.sid); }));
    if (r.chart) answerChart(r.chart);
    if (r.map_focus) { state.map = 'china'; segOn('map', 'china'); renderMap(state.data.geo); }
  }
  const hasFilters = f => f && (f.year_from || f.year_to || f.line || f.supplier || f.province || f.district);
  function answerChart(spec) {
    if (charts.answer) charts.answer.dispose();
    delete charts.answer;
    const c = chart('answer');
    if (!c) return;
    if (spec.type === 'trend' || spec.type === 'yearly') {
      const d = spec.data;
      c.setOption({ grid: { left: 40, right: 50, top: 24, bottom: 24 }, legend: { right: 0, textStyle: { color: C.muted, fontSize: 11 } },
        tooltip: Object.assign({}, TT, { trigger: 'axis', formatter: ps => { const x = d[ps[0].dataIndex]; return tip(x.year + ' 年', [['合同', x.contracts + ' 份'], ['合同文本金额', moneyText(x.extracted)]]); } }),
        xAxis: Object.assign({ type: 'category', data: d.map(x => String(x.year)) }, axisBase, { splitLine: { show: false } }),
        yAxis: [Object.assign({ type: 'value', name: '份' }, axisBase), Object.assign({ type: 'value', name: '万元' }, axisBase, { splitLine: { show: false } })],
        series: [{ name: '合同份数', type: 'bar', barMaxWidth: 18, data: d.map(x => x.contracts), itemStyle: { color: C.cyan, borderRadius: [3, 3, 0, 0] } },
          { name: '合同文本金额', type: 'line', yAxisIndex: 1, smooth: true, data: d.map(x => +wan(x.extracted).toFixed(1)), itemStyle: { color: C.amber }, lineStyle: { color: C.amber } }] });
    } else if (spec.type === 'bar') {
      const money = spec.unit === '元';
      c.setOption({ grid: { left: 8, right: 60, top: 8, bottom: 8, containLabel: true }, xAxis: { type: 'value', show: false },
        tooltip: Object.assign({}, TT, { formatter: p => tip(spec.labels[spec.labels.length - 1 - p.dataIndex] || p.name, [['数值', money ? moneyText(p.value * 1e4) : p.value + ' ' + spec.unit]]) }),
        yAxis: Object.assign({ type: 'category', data: spec.labels.map(x => short(x.replace(/有限公司|有限责任公司/g, ''), 12)).reverse() }, axisBase, { axisLabel: { color: C.text, fontSize: 11 } }),
        series: [{ type: 'bar', barWidth: 12, data: spec.values.map(v => money ? +(v / 1e4).toFixed(1) : v).reverse(), itemStyle: { borderRadius: 6, color: C.teal },
          label: { show: true, position: 'right', color: C.text, fontSize: 11, formatter: p => money ? p.value + ' 万' : p.value + ' ' + spec.unit } }] });
      if (spec.ids) c.on('click', p => openProfile(spec.ids[spec.ids.length - 1 - p.dataIndex]));
    } else if (spec.type === 'pie') {
      c.setOption({ color: PALETTE, tooltip: Object.assign({}, TT, { formatter: p => tip(p.name, [['数值', spec.items[p.dataIndex] && spec.items[p.dataIndex].value > 1000 ? moneyText(p.value) : p.value], ['占比', p.percent + '%']]) }),
        series: [{ type: 'pie', radius: ['38%', '70%'], label: { color: C.text, fontSize: 11, formatter: p => short(p.name, 10) + ' ' + p.percent + '%' }, data: spec.items }] });
    } else if (spec.type === 'price') {
      c.setOption({ grid: { left: 60, right: 16, top: 20, bottom: 36 },
        tooltip: Object.assign({}, TT, { trigger: 'axis', formatter: ps => { const e = spec.entries[ps[0].dataIndex]; return tip(e.supplier, [['中位单价', '¥' + e.median], ['区间', '¥' + e.min + ' ～ ¥' + e.max]]); } }),
        xAxis: Object.assign({ type: 'category', data: spec.entries.map(e => short(e.supplier.replace(/有限公司|有限责任公司/g, ''), 8)) }, axisBase, { axisLabel: { color: C.text, fontSize: 11, interval: 0 } }),
        yAxis: Object.assign({ type: 'value', name: '元/' + spec.unit }, axisBase),
        series: [{ type: 'bar', barMaxWidth: 34, data: spec.entries.map(e => num(e.median)), itemStyle: { color: C.cyan, borderRadius: [4, 4, 0, 0] }, label: { show: true, position: 'top', color: C.text, formatter: p => '¥' + fmt(p.value) } }] });
    }
  }

  // ------------------------------------------------------------------ controls
  root.addEventListener('click', e => {
    const b = e.target.closest('button, [data-clear]');
    if (!b) return;
    if (b.dataset.clear) { const k = b.dataset.clear; setFilters(k === 'province' ? { province: '', district: '' } : { [k]: '' }); if (k === 'province') { state.map = 'china'; segOn('map', 'china'); } }
    else if (b.dataset.map) { state.map = b.dataset.map; segOn('map', state.map); if (state.map === 'china' && state.filters.province === '北京市') setFilters({ province: '', district: '' }); else renderMap(state.data.geo); }
    else if (b.dataset.layer) { state.layer = b.dataset.layer; segOn('layer', state.layer); renderMap(state.data.geo); }
    else if (b.dataset.rank) { state.rank = b.dataset.rank; segOn('rank', state.rank); renderRanking(state.data.ranking); }
    else if (b.dataset.action === 'reset') { state.map = 'china'; segOn('map', 'china'); setFilters({}, true); }
    else if (b.dataset.action === 'graph-reset') setFilters({ supplier: '' });
    else if (b.dataset.action === 'theme') setTheme(themeName === 'dark' ? 'light' : 'dark');
    else if (b.dataset.action === 'fullscreen') { if (root.classList.contains('ck-full')) { if (document.fullscreenElement) document.exitFullscreen().catch(() => {}); setFull(false); } else { setFull(true); if (root.requestFullscreen) root.requestFullscreen().catch(() => {}); } }
    else if (b.hasAttribute('data-region-close')) { $('[data-region]').hidden = true; }
    else if (b.dataset.q) { $('[data-ask-form] input').value = b.dataset.q; ask(b.dataset.q); }
  });
  $$('[data-filter]').forEach(sel => sel.addEventListener('change', () => setFilters({ [sel.dataset.filter]: sel.value })));
  $('[data-ask-form]').addEventListener('submit', e => { e.preventDefault(); const q = e.target.question.value.trim(); if (q) ask(q); });
  maskEl.addEventListener('click', closeProfile);
  function setFull(on) {
    root.classList.toggle('ck-full', on);
    document.body.classList.toggle('ck-presenting', on);
    const label = $('[data-action="fullscreen"] span');
    if (label) label.textContent = on ? '退出大屏' : '大屏';
    resizeAll();
  }
  document.addEventListener('keydown', e => {
    if (e.key !== 'Escape') return;
    if (drawerEl.classList.contains('open')) closeProfile();
    else if (root.classList.contains('ck-full')) setFull(false);
  });
  let resizeTimer;
  const resizeAll = () => { clearTimeout(resizeTimer); resizeTimer = setTimeout(() => { Object.values(charts).forEach(c => c && !c.isDisposed() && c.resize()); drawerCharts.forEach(c => c.resize()); }, 120); };
  window.addEventListener('resize', resizeAll);
  // Leave presentation mode only when the user leaves a native full screen that really took effect (some
  // embedded browsers grant and withdraw it at once; the CSS presentation mode then stays on).
  let nativeSince = 0;
  document.addEventListener('fullscreenchange', () => {
    if (document.fullscreenElement === root) { nativeSince = Date.now(); resizeAll(); return; }
    const held = nativeSince && Date.now() - nativeSince > 800;
    nativeSince = 0;
    if (held && root.classList.contains('ck-full')) setFull(false); else resizeAll();
  });

  themeLabel();
  loadMaps().then(refresh).catch(e => { $('[data-loading]').hidden = true; showError('地图资源加载失败：' + e.message); refresh(); });
})();
