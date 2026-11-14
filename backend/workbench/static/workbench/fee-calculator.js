/* 费用测算: live recalculation of the quote summary while rates are edited.
   Mirrors backend/quotation/services.pricing_summary; the server recalculates on save and stays authoritative. */
(function () {
  'use strict';
  var dataNode = document.getElementById('fee-data');
  var form = document.getElementById('fee-form');
  if (!dataNode || !form) return;
  var data = JSON.parse(dataNode.textContent);

  function field(name) { return form.querySelector('[data-fee="' + name + '"]'); }
  function num(input) {
    if (!input) return null;
    var text = String(input.value || '').trim().replace(/,/g, '');
    if (text === '' || isNaN(Number(text))) return null;
    return Number(text);
  }
  function cents(value) { return Math.round(Number(value) * 100); }
  function share(baseCents, ratePercent) { return Math.round(baseCents * ratePercent / 100 + 1e-7); }
  function money(c) { return (c / 100).toFixed(2); }
  function rate(r) { return (Math.round(r * 10000) / 10000).toString(); }
  function set(id, text) { var el = document.getElementById(id); if (el) el.textContent = text; }

  var reco = data.recommended;
  var defaults = data.defaults;
  var methods = data.methods;     // {general: '9', simplified: '3', included: '', custom: null}

  function compute() {
    var base = cents(data.base);
    var exempt = cents(data.tax_exempt);
    var amount = num(field('amount'));
    var safetyIn = num(field('safety'));
    var otherIn = num(field('other'));
    var legacy = num(field('legacyrate'));
    var safety = null, safetyRate = null, measures, measuresRate = null, explicit = true, note;
    if (amount !== null) {
      measures = cents(amount); note = '已设置固定金额';
    } else if (safetyIn !== null || otherIn !== null) {
      safetyRate = safetyIn || 0; measuresRate = safetyRate + (otherIn || 0);
      safety = share(base, safetyRate); measures = safety + share(base, otherIn || 0);
      note = '按本报价费率';
    } else if (legacy !== null) {
      measuresRate = legacy; measures = share(base, legacy); note = '按清单合计 ' + rate(legacy) + '%';
    } else if (reco) {
      explicit = false;
      safetyRate = reco.safety_rate === '' ? null : Number(reco.safety_rate);
      var other = Number(reco.other_measures_rate);
      safety = safetyRate === null ? null : share(base, safetyRate);
      measures = (safety || 0) + share(base, other);
      measuresRate = (safetyRate || 0) + other;
      note = '按同类历史样本中位数推荐';
    } else {
      explicit = false; measuresRate = Number(defaults.quote_measures_rate);
      measures = share(base, measuresRate); note = '缺少可靠历史样本，暂按系统默认费率估算';
    }
    var otherItems = num(field('otheritems')); otherItems = otherItems === null ? 0 : cents(otherItems);
    var feesRate = num(field('fees')); if (feesRate === null) feesRate = Number(defaults.quote_fees_rate);
    var fees = share(base, feesRate);
    var method = field('method').value;
    var taxRate;
    if (method === 'included') taxRate = 0;
    else if (method === 'custom') taxRate = num(field('taxrate')) || 0;
    else if (method) taxRate = Number(methods[method]);
    else taxRate = Number(defaults.quote_vat_rate);
    var taxBase = method === 'included' ? 0 : base - exempt + measures + otherItems + fees;
    var tax = share(taxBase, taxRate);
    var total = base + measures + otherItems + fees + tax;

    set('fv-measures', money(measures));
    set('fn-measures', measuresRate === null ? '固定金额' : rate(measuresRate) + '%');
    set('fv-safety', safety === null ? '—' : money(safety));
    set('fn-safety', safetyRate === null ? '未单列' : rate(safetyRate) + '%');
    set('fv-other', money(measures - (safety || 0)));
    set('fv-otheritems', money(otherItems));
    set('fv-fees', money(fees)); set('fn-fees', rate(feesRate) + '%');
    set('fv-tax', money(tax)); set('fn-tax', rate(taxRate) + '%');
    set('fv-total', money(total));
    var formal = explicit && method !== '' && data.complete;
    var state = document.getElementById('fee-state');
    if (state) {
      state.textContent = formal ? '已明确' : '估算';
      state.className = 'tag ' + (formal ? 'tag-ok' : 'tag-warn');
    }
    set('fee-note', note + '。修改费率即时重算；保存后写入报价汇总与导出的 Excel 报价书。');
    var warn = document.getElementById('fee-safety-warn');
    if (warn) warn.hidden = !(safetyIn !== null && data.safety_min !== '' && safetyIn < Number(data.safety_min));
    var rateRow = document.getElementById('fee-tax-rate-row');
    if (rateRow) rateRow.hidden = method !== 'custom';
  }

  form.addEventListener('input', compute);
  form.addEventListener('change', compute);
  var adopt = document.getElementById('fee-adopt');
  if (adopt && reco) {
    adopt.addEventListener('click', function () {
      if (field('amount')) field('amount').value = '';
      if (field('safety')) field('safety').value = reco.safety_rate;
      if (field('other')) field('other').value = reco.other_measures_rate;
      compute();
    });
  }
  var category = document.getElementById('fee-category');
  var reload = document.getElementById('fee-reload');
  if (category && reload) {
    category.addEventListener('change', function () {
      reload.href = category.value ? '?category=' + encodeURIComponent(category.value) : '?';
    });
  }
  compute();
})();
